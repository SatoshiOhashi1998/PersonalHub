
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import request

from app.models import db, Comment
from app.media.media_downloader import download
from app.media.media_paths import get_media_directories
from app.youtube.youtube_api import (
    fetch_youtube_video_info,
    fetch_youtube_videos,
)
from app.utils.api_response import success, error
from app.notes.export_comments import (
    export_channel_comments_to_md,
    export_tag_comments_to_md,
)


JST = ZoneInfo("Asia/Tokyo")


def register_watch_comment(video_id, media_type="youtube"):
    """動画の視聴日コメントを登録する。

    同じ動画・同じ日付の初期コメントが存在する場合は登録しない。
    """

    now = datetime.now(JST)
    today = now.date().isoformat()

    initial_content = f"視聴日: {today}"

    # 同じ動画・同じ日付の初期コメントが存在するか確認
    existing_comment = Comment.query.filter_by(
        video_id=video_id,
        media_type=media_type,
        content=initial_content,
    ).first()

    if existing_comment:
        return False

    # 初期コメントを登録
    comment = Comment(
        video_id=video_id,
        author="ゲスト",
        media_type=media_type,
        content=initial_content,
        created_at=now,
    )

    db.session.add(comment)
    db.session.commit()

    return True


def register_youtube_routes(api_bp):
    """YouTube関連のAPIルートを登録する。"""

    @api_bp.route("/api/youtube/download", methods=["GET", "POST"])
    def download_video():
        if request.method == "GET":
            try:
                return success(get_media_directories())

            except Exception as e:
                return error(str(e), 500)

        data = request.json or {}

        video_id = data.get("video_id")
        save_dir = data.get("save_dir")

        if not video_id or not save_dir:
            return error(
                "video_id and save_dir are required",
                400,
            )

        try:
            target_path = download(
                video_id=video_id,
                save_dir=save_dir,
                quality=data.get("save_quality", "1080"),
                start_time=data.get("start_time"),
                end_time=data.get("end_time"),
                download_type=data.get("download_type", "video"),
            )

            return success(
                data={
                    "path": target_path,
                },
                message=f"{video_id} のダウンロードが完了しました",
            )

        except Exception as e:
            return error(
                f"ダウンロードに失敗しました: {str(e)}",
                500,
            )

    @api_bp.route("/api/youtube/search", methods=["GET"])
    def search_youtube():
        query = request.args.get("q", "")

        if not query:
            return success([])

        try:
            items = fetch_youtube_videos(query)

            return success(items)

        except Exception as e:
            traceback.print_exc()

            return error(str(e), 500)


    @api_bp.route("/api/youtube/cache/videos", methods=["GET"])
    def list_youtube_video_cache():
        """YouTube動画キャッシュを検索・ページングして返す。"""
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            page = max(request.args.get("page", default=1, type=int), 1)
            per_page = request.args.get("per_page", default=30, type=int)
            per_page = min(max(per_page, 1), 100)
            keyword = request.args.get("q", "").strip() or None
            search_field = request.args.get("search_field", "all")
            channel_id = request.args.get("channel_id") or None
            tag = request.args.get("tag")
            if tag is not None:
                tag = tag.strip()
                if not tag:
                    return error("タグを指定してください。", 400)
            start_date = request.args.get("start_date") or None
            end_date = request.args.get("end_date") or None
            sort_by = request.args.get("sort_by", "published_at")
            sort_order = request.args.get("sort_order", "desc")

            # Invalid date values are rejected instead of silently producing confusing results.
            try:
                for date_value in (start_date, end_date):
                    if date_value:
                        datetime.strptime(date_value, "%Y-%m-%d")
            except ValueError:
                return error("Dates must use YYYY-MM-DD format", 400)

            if start_date and end_date and start_date > end_date:
                return error("start_date must be before or equal to end_date", 400)

            cache_db = YouTubeDB()
            channel_ids = (
                cache_db.list_channel_ids_by_tag(tag)
                if tag is not None
                else None
            )
            filters = {
                "keyword": keyword,
                "search_field": search_field,
                "channel_id": channel_id,
                "start_date": start_date,
                "end_date": end_date,
            }
            if tag is not None:
                filters["channel_ids"] = channel_ids

            total = cache_db.count_videos(**filters)
            items = cache_db.list_video_details(
                limit=per_page,
                offset=(page - 1) * per_page,
                sort_by=sort_by,
                sort_order=sort_order,
                **filters,
            )

            return success({
                "items": items,
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "total_pages": (total + per_page - 1) // per_page,
                },
                "summary": {
                    "videos": cache_db.count_videos(),
                    "channels": cache_db.count_channels(),
                },
            })
        except Exception as e:
            traceback.print_exc()
            return error(str(e), 500)

    @api_bp.route("/api/youtube/cache/channels", methods=["GET"])
    def list_youtube_video_cache_channels():
        """動画キャッシュに含まれるチャンネル一覧を返す。"""
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            return success(YouTubeDB().list_all_channels())
        except Exception as e:
            traceback.print_exc()
            return error(str(e), 500)

    @api_bp.route("/api/youtube/cache/tags", methods=["GET"])
    def list_youtube_cache_tags():
        """全チャンネルに登録されたタグ一覧を返す。"""
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            return success(YouTubeDB().list_tags())
        except Exception as e:
            traceback.print_exc()
            return error(str(e), 500)

    @api_bp.route("/api/youtube/cache/channels/<channel_id>/tags", methods=["GET", "POST", "PUT", "DELETE"])
    def manage_youtube_channel_tags(channel_id):
        """チャンネル単位のタグを取得・追加・更新・削除する。"""
        from myutils.youtube_api.youtube_db import YouTubeDB

        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)

        cache_db = YouTubeDB()

        try:
            if request.method == "GET":
                return success({
                    "channel_id": channel_id,
                    "tags": cache_db.get_channel_tags(channel_id),
                })

            if request.method == "POST":
                tags = cache_db.insert_channel_tag(channel_id, data.get("tag"))
                message = "タグを追加しました。"
            elif request.method == "PUT":
                tags = cache_db.update_channel_tag(
                    channel_id,
                    data.get("old_tag"),
                    data.get("new_tag"),
                )
                message = "タグ名を変更しました。"
            else:
                tags = cache_db.delete_channel_tag(channel_id, data.get("tag"))
                message = "タグを削除しました。"

            return success(
                data={"channel_id": channel_id, "tags": tags},
                message=message,
            )
        except ValueError as e:
            return error(str(e), 400)
        except Exception as e:
            traceback.print_exc()
            return error(f"チャンネルタグの操作に失敗しました: {e}", 500)

    @api_bp.route("/api/youtube/comments/export", methods=["POST"])
    def export_youtube_channel_comments():
        """指定チャンネルのPersonalHubコメントをMarkdown出力する。"""
        import re

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)

        channel_id = data.get("channel_id")
        if not isinstance(channel_id, str):
            return error("有効なYouTubeチャンネルIDを指定してください。", 400)

        channel_id = channel_id.strip()
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
            return error("有効なYouTubeチャンネルIDを指定してください。", 400)

        try:
            result = export_channel_comments_to_md(channel_id)
            return success(
                data=result,
                message="チャンネルコメントをMarkdownに出力しました。",
            )
        except ValueError as e:
            return error(str(e), 400)
        except Exception as e:
            traceback.print_exc()
            return error(f"チャンネルコメントの出力に失敗しました: {e}", 500)

    @api_bp.route("/api/youtube/comments/export-by-tag", methods=["POST"])
    def export_youtube_tag_comments():
        """指定タグが付いた全チャンネルのコメントをMarkdown出力する。"""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)

        tag = data.get("tag")
        if not isinstance(tag, str) or not tag.strip():
            return error("タグを指定してください。", 400)

        try:
            result = export_tag_comments_to_md(tag.strip())
            return success(
                data=result,
                message="タグのコメントをMarkdownに出力しました。",
            )
        except ValueError as e:
            return error(str(e), 400)
        except Exception as e:
            traceback.print_exc()
            return error(f"タグコメントの出力に失敗しました: {e}", 500)

    @api_bp.route("/api/youtube/cache/refresh", methods=["POST"])
    def refresh_youtube_video_cache():
        """チャンネルと公開日範囲を指定して動画キャッシュを更新する。"""
        import re
        from myutils.youtube_api import create_youtube_api

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)

        raw_channel_id = data.get("channel_id")
        if not isinstance(raw_channel_id, str):
            return error("有効なYouTubeチャンネルIDを指定してください。", 400)

        channel_id = raw_channel_id.strip()
        start_date = data.get("start_date")
        end_date = data.get("end_date")

        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
            return error("有効なYouTubeチャンネルIDを指定してください。", 400)

        try:
            for value in (start_date, end_date):
                if not isinstance(value, str):
                    raise ValueError
                datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            return error("開始日・終了日はYYYY-MM-DD形式で指定してください。", 400)

        if start_date > end_date:
            return error("開始日は終了日以前の日付を指定してください。", 400)

        try:
            youtube_api = create_youtube_api()
            result = youtube_api.refresh_channel_videos_by_date(
                channel_id=channel_id,
                start_date=start_date,
                end_date=end_date,
                get_duration=True,
            )
            return success(
                data=result,
                message="YouTube動画キャッシュを更新しました。",
            )
        except ValueError as e:
            return error(str(e), 400)
        except Exception as e:
            traceback.print_exc()
            return error(f"YouTubeキャッシュの更新に失敗しました: {e}", 500)

    @api_bp.route("/api/youtube/cache/videos/<video_id>", methods=["GET"])
    def get_youtube_video_cache(video_id):
        """指定したYouTube動画のキャッシュ詳細を返す。"""
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            cache_db = YouTubeDB()
            video = cache_db.get_video_details_by_id(video_id)

            if video is None:
                return error("Cached video not found", 404)

            return success(video)
        except Exception as e:
            traceback.print_exc()
            return error(str(e), 500)

    @api_bp.route("/api/youtube/<video_id>/info", methods=["GET"])
    def get_youtube_info(video_id):
        try:
            # YouTube APIから動画情報を取得
            video_info = fetch_youtube_video_info(video_id)

            if not video_info:
                return error("Video not found", 404)

            # 視聴日コメントを登録
            register_watch_comment(video_id)

            return success(video_info)

        except Exception as e:
            db.session.rollback()
            traceback.print_exc()

            return error(str(e), 500)


    @api_bp.route("/api/youtube/cache/search", methods=["GET"])
    def search_youtube_video_cache():
        """複数タグとAND/ORキーワード式でYouTube動画キャッシュを検索する。"""
        from myutils.youtube_api.youtube_db import YouTubeDB
        from app.youtube.cache_search import parse_keyword_groups, search_cached_videos

        try:
            page = max(request.args.get("page", default=1, type=int), 1)
            per_page = min(max(request.args.get("per_page", default=45, type=int), 1), 100)
            keyword = request.args.get("q", "").strip()
            tags = request.args.getlist("tag")
            if len(tags) == 1 and "," in tags[0]:
                tags = [part.strip() for part in tags[0].split(",")]
            tags = [tag.strip() for tag in tags if tag and tag.strip()]
            tag_operator = request.args.get("tag_operator", "or").lower()
            search_field = request.args.get("search_field", "all")
            channel_id = request.args.get("channel_id") or None
            start_date = request.args.get("start_date") or None
            end_date = request.args.get("end_date") or None
            sort_by = request.args.get("sort_by", "published_at")
            sort_order = request.args.get("sort_order", "desc")

            if tag_operator not in {"and", "or"}:
                return error("tag_operatorはandまたはorを指定してください。", 400)

            try:
                for date_value in (start_date, end_date):
                    if date_value:
                        datetime.strptime(date_value, "%Y-%m-%d")
            except ValueError:
                return error("Dates must use YYYY-MM-DD format", 400)

            if start_date and end_date and start_date > end_date:
                return error("start_date must be before or equal to end_date", 400)

            keyword_groups = parse_keyword_groups(keyword)
            result = search_cached_videos(
                YouTubeDB(),
                keyword_groups=keyword_groups,
                search_field=search_field,
                tags=tags,
                tag_operator=tag_operator,
                page=page,
                per_page=per_page,
                sort_by=sort_by,
                sort_order=sort_order,
                channel_id=channel_id,
                start_date=start_date,
                end_date=end_date,
            )
            return success(result)
        except ValueError as e:
            return error(str(e), 400)
        except Exception as e:
            traceback.print_exc()
            return error(str(e), 500)
