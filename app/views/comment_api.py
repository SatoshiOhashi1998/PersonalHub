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
        comments = (
            Comment.query
            .filter_by(
                video_id=video_id,
            )
            .order_by(Comment.created_at.desc())
            .all()
        )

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
