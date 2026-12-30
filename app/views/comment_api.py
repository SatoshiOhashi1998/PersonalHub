from flask import request
from datetime import datetime

from app.models import Comment, db
from app.notes.export_comments import (
    export_comments_to_md,
    export_today_comments_to_md,
)
from app.notes.note_manager import add_comment_summary_to_weekly_note
from app.utils.api_response import success, error


def register_comment_routes(api_bp):
    """コメント関連のAPIルートを登録する。"""

    @api_bp.route("/api/comments/<video_id>", methods=["GET"])
    def get_comments(video_id):
        comments_query = Comment.query.filter_by(video_id=video_id)
        media_type = request.args.get("type", "").strip()
        if media_type:
            comments_query = comments_query.filter(
                Comment.media_type == media_type
            )

        comments = comments_query.order_by(
            Comment.created_at.desc()
        ).all()

        return success([
            {
                "id": comment.id,
                "video_id": comment.video_id,
                "author": comment.author,
                "media_type": comment.media_type,
                "content": comment.content,
                "created_at": comment.created_at.isoformat(),
            }
            for comment in comments
        ])

    @api_bp.route("/api/database/comments/with-media", methods=["GET"])
    def get_comments_with_media():
        """コメントと関連メディアのタイトルをまとめて返す。"""
        try:
            comments = (
                Comment.query
                .order_by(Comment.created_at.desc(), Comment.id.desc())
                .all()
            )

            # コメントに含まれるIDだけを対象にし、動画・音声DBは種別ごとに
            # まとめて参照する。メディアAPIの公開IDはnew_nameの拡張子を除いた値。
            media_ids = {
                comment.video_id
                for comment in comments
                if comment.video_id
            }
            titles = {}

            if media_ids:
                import os
                from app.models import MusicDataModel, VideoDataModel

                for model, media_type in (
                    (VideoDataModel, "video"),
                    (MusicDataModel, "audio"),
                ):
                    records = model.query.all()
                    for record in records:
                        public_id = os.path.splitext(record.new_name)[0]
                        if public_id in media_ids:
                            titles[(media_type, public_id)] = (
                                record.original_name or record.new_name
                            )

            # YouTubeキャッシュは別DBのため、対象IDのみ参照する。
            youtube_ids = {
                comment.video_id
                for comment in comments
                if "youtube" in (comment.media_type or "").lower()
            }
            if youtube_ids:
                from myutils.youtube_api.youtube_db import YouTubeDB

                cache_db = YouTubeDB()
                for video_id in youtube_ids:
                    try:
                        cached_video = cache_db.get_video_details_by_id(video_id)
                        if cached_video:
                            titles[("youtube", video_id)] = (
                                cached_video.get("title")
                                or cached_video.get("video_title")
                            )
                    except Exception:
                        # 一部キャッシュの欠落・破損でコメント一覧全体を失敗させない。
                        continue

            result = []
            for comment in comments:
                media_type = (comment.media_type or "").lower()
                if "youtube" in media_type:
                    title = titles.get(("youtube", comment.video_id))
                elif "audio" in media_type or "music" in media_type:
                    title = titles.get(("audio", comment.video_id))
                else:
                    title = titles.get(("video", comment.video_id))

                result.append({
                    "id": comment.id,
                    "video_id": comment.video_id,
                    "author": comment.author,
                    "media_type": comment.media_type,
                    "content": comment.content,
                    "created_at": (
                        comment.created_at.isoformat()
                        if comment.created_at else None
                    ),
                    "media_title": title,
                })

            return success(result)
        except Exception as exc:
            return error(str(exc), 500)

    @api_bp.route("/api/database/watch-history", methods=["GET"])
    def get_watch_history():
        """指定期間の視聴履歴とYouTube動画キャッシュをまとめて返す。"""
        import re
        from myutils.youtube_api.youtube_db import YouTubeDB

        date_pattern = re.compile(r"視聴日:\s*(\d{4}-\d{2}-\d{2})")
        start_value = request.args.get("from", "")
        end_value = request.args.get("to", "")
        try:
            start_date = datetime.strptime(start_value, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_value, "%Y-%m-%d").date()
            if start_date > end_date:
                return error("開始日は終了日以前の日付を指定してください", 400)
        except ValueError:
            return error("開始日と終了日はYYYY-MM-DD形式で指定してください", 400)

        try:
            video_id = request.args.get("video_id", "").strip()
            comments_query = Comment.query.filter(
                Comment.content.like("%視聴日:%")
            )
            if video_id:
                comments_query = comments_query.filter(Comment.video_id == video_id)
            comments = comments_query.order_by(
                Comment.created_at.desc(), Comment.id.desc()
            ).all()
            grouped = {}
            for comment in comments:
                if not comment.video_id:
                    continue
                match = date_pattern.search(comment.content or "")
                if not match:
                    continue
                try:
                    watched_date = datetime.strptime(match.group(1), "%Y-%m-%d").date()
                except ValueError:
                    continue
                if start_date <= watched_date <= end_date:
                    video_id = str(comment.video_id).strip()
                    if video_id:
                        grouped.setdefault(video_id, []).append(watched_date.isoformat())

            cache_db = YouTubeDB()
            result = []
            for video_id, dates in grouped.items():
                dates.sort(reverse=True)
                try:
                    video = cache_db.get_video_details_by_id(video_id)
                except Exception:
                    video = None
                result.append({
                    "videoId": video_id,
                    "video": video,
                    "dates": dates,
                    "latestDate": dates[0] if dates else "",
                })

            result.sort(key=lambda item: item["latestDate"], reverse=True)
            return success(result)
        except Exception as exc:
            return error(str(exc), 500)

    @api_bp.route("/api/comments/<video_id>", methods=["POST"])
    def create_comment(video_id):
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return error("リクエストボディはJSONオブジェクトで指定してください", 400)

        required_fields = ("media_type", "content")
        missing_fields = [
            field for field in required_fields
            if not data.get(field)
        ]

        if missing_fields:
            return error(
                f"必須項目が不足しています: {', '.join(missing_fields)}",
                400,
            )

        comment = Comment(
            video_id=video_id,
            media_type=data["media_type"],
            content=data["content"],
        )

        # ここから下は既存の保存処理・レスポンスを維持

        db.session.add(comment)
        db.session.commit()

        return success(
            message="コメントを投稿しました",
            status_code=201,
        )

    @api_bp.route("/api/comments/<int:comment_id>", methods=["PUT"])
    def update_comment(comment_id):
        comment = Comment.query.get(comment_id)

        if not comment:
            return error("Comment not found", 404)

        data = request.get_json()

        comment.content = data["content"]

        db.session.commit()

        return success({
            "id": comment.id,
            "video_id": comment.video_id,
            "media_type": comment.media_type,
            "content": comment.content,
            "created_at": comment.created_at.isoformat(),
        })

    @api_bp.route("/api/comments/<int:comment_id>", methods=["DELETE"])
    def delete_comment(comment_id):
        comment = Comment.query.get(comment_id)

        if not comment:
            return error("Comment not found", 404)

        db.session.delete(comment)
        db.session.commit()

        return success(
            message="コメントを削除しました",
        )

    @api_bp.route("/api/comments/<video_id>/others", methods=["GET"])
    def get_other_comments(video_id):
        exclude_type = request.args.get(
            "exclude_type",
            "youtube",
        )

        comments = (
            Comment.query
            .filter(
                Comment.video_id == video_id,
                Comment.media_type != exclude_type,
            )
            .order_by(Comment.created_at.desc())
            .all()
        )

        return success([
            {
                "id": comment.id,
                "video_id": comment.video_id,
                "media_type": comment.media_type,
                "content": comment.content,
                "created_at": comment.created_at.isoformat(),
            }
            for comment in comments
        ])

    @api_bp.route("/api/comments/export", methods=["GET"])
    def export_comments():
        export_today_comments_to_md()

        return success(
            message="本日のコメントを出力しました",
        )

    @api_bp.route("/api/comments/export/<date_str>", methods=["GET"])
    def export_comments_by_date(date_str):
        try:
            target_date = datetime.strptime(
                date_str,
                "%Y-%m-%d",
            ).date()

        except ValueError:
            return error(
                "日付はYYYY-MM-DD形式で指定してください",
                400,
            )

        file_path = export_comments_to_md(
            target_date=target_date,
        )

        return success(
            data={
                "date": date_str,
                "file_path": file_path,
            },
            message="コメントを出力しました",
        )

    @api_bp.route("/api/comments/add-summary", methods=["GET"])
    def add_comment_summary():
        try:
            add_comment_summary_to_weekly_note()

            return success(
                message="今週のComment Summaryを更新しました",
            )

        except Exception as e:
            return error(str(e), 500)

    @api_bp.route("/api/comments/add-summary/<date_str>", methods=["GET"])
    def add_comment_summary_by_date(date_str):
        try:
            target_date = datetime.strptime(
                date_str,
                "%Y-%m-%d",
            )

        except ValueError:
            return error(
                "日付はYYYY-MM-DD形式で指定してください",
                400,
            )

        try:
            add_comment_summary_to_weekly_note(
                target_date=target_date,
            )

            return success(
                data={
                    "date": date_str,
                },
                message="Comment Summaryを更新しました",
            )

        except Exception as e:
            return error(str(e), 500)
