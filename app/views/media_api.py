import locale
import os
from pathlib import Path
from urllib.parse import quote

from flask import jsonify, send_from_directory, request
from sqlalchemy import or_

from app.models import MusicDataModel, VideoDataModel, db
from app.media.media_paths import MEDIA_BASE_PATHS
from app.media.audio_manager import (
    remove_nonexistent_audio_files_from_db,
    rename_musics_and_save_metadata,
)
from app.media.video_manager import (
    remove_nonexistent_files_from_db,
    rename_videos_and_save_metadata,
)

from app.utils.api_response import success, error


def _register_exercise_watch_comment(video_id: str, media_type: str) -> bool:
    """運動タグ付きYouTube動画に対応するローカルメディアへ視聴日コメントを登録する。"""
    from myutils.youtube_api.youtube_db import YouTubeDB
    from app.views.youtube_api_view import register_watch_comment

    cache_db = YouTubeDB()
    cached_video = cache_db.get_video_details_by_id(video_id)
    if not cached_video:
        return False

    channel_id = cached_video.get("channel_id")
    if not channel_id or "運動" not in cache_db.get_channel_tags(channel_id):
        return False

    return register_watch_comment(video_id, media_type=media_type)


def _thumbnail_url_from_cache_record(cached_video: dict | None) -> str | None:
    if not cached_video:
        return None

    for key in ("thumbnail_high", "thumbnail_medium", "thumbnail_default"):
        url = cached_video.get(key)
        if isinstance(url, str) and url.strip():
            return url.strip()

    return None


def _get_youtube_thumbnail_urls(video_ids) -> dict[str, str | None]:
    """YouTubeキャッシュから複数メディアのサムネイルURLを取得する。"""
    video_ids = list(video_ids)
    if not video_ids:
        return {}

    try:
        from myutils.youtube_api.youtube_db import YouTubeDB

        cache_db = YouTubeDB()
        thumbnails = {}
        for video_id in video_ids:
            try:
                cached_video = cache_db.get_video_details_by_id(video_id)
                thumbnails[video_id] = _thumbnail_url_from_cache_record(cached_video)
            except Exception:
                # 1件のキャッシュ取得失敗で一覧全体を失敗させない。
                import traceback
                traceback.print_exc()
                thumbnails[video_id] = None
        return thumbnails
    except Exception:
        # サムネイル取得失敗でローカルメディア一覧の表示を妨げない。
        import traceback
        traceback.print_exc()
        return {video_id: None for video_id in video_ids}


def _get_youtube_thumbnail_url(video_id: str) -> str | None:
    return _get_youtube_thumbnail_urls([video_id]).get(video_id)


def _get_local_thumbnail_filename(video_id: str) -> str | None:
    """THUMBNAIL_DIRからIDと一致する画像ファイル名を取得する。"""
    thumbnail_dir = os.getenv("THUMBNAIL_DIR")
    if not thumbnail_dir or not video_id or os.path.basename(video_id) != video_id:
        return None

    directory = Path(thumbnail_dir)
    if not directory.is_dir():
        return None

    extension_priority = {".jpg": 0, ".jpeg": 1, ".png": 2, ".webp": 3, ".gif": 4}
    matches = []
    try:
        for path in directory.iterdir():
            if path.is_file() and path.stem == video_id and path.suffix.lower() in extension_priority:
                matches.append(path.name)
    except OSError:
        return None

    if not matches:
        return None

    matches.sort(key=lambda name: (extension_priority[Path(name).suffix.lower()], name.lower()))
    return matches[0]


def _get_media_thumbnail_url(video_id: str) -> str | None:
    """YouTubeキャッシュを優先し、なければローカル画像を返す。"""
    cached_url = _get_youtube_thumbnail_url(video_id)
    if cached_url:
        return cached_url
    filename = _get_local_thumbnail_filename(video_id)
    return f"/api/media/thumbnails/{quote(filename)}" if filename else None


def _get_media_thumbnail_urls(video_ids) -> dict[str, str | None]:
    """一覧用にYouTubeキャッシュ優先でサムネイルURLを取得する。"""
    video_ids = list(video_ids)
    thumbnails = _get_youtube_thumbnail_urls(video_ids)
    for video_id in video_ids:
        if not thumbnails.get(video_id):
            filename = _get_local_thumbnail_filename(video_id)
            thumbnails[video_id] = f"/api/media/thumbnails/{quote(filename)}" if filename else None
    return thumbnails


def _format_media_item(item, media_type: str) -> dict:
    """メディアモデルをAPIレスポンス形式に変換する。"""
    directory = os.path.dirname(item.path)

    dirpath = directory

    for base_path in MEDIA_BASE_PATHS:
        try:
            relative_path = os.path.relpath(
                directory,
                base_path,
            )

            # base_path自身の場合
            if relative_path == ".":
                dirpath = ""
                break

            # base_path配下の場合
            if (
                not relative_path.startswith("..")
                and not os.path.isabs(relative_path)
            ):
                dirpath = relative_path
                break

        except ValueError:
            # Windowsでドライブが異なる場合など
            continue

    return {
        "id": os.path.splitext(item.new_name)[0],
        "dirpath": dirpath,
        "filename": item.new_name,
        "filetitle": item.original_name,
        "type": media_type,
    }


def register_media_routes(api_bp):
    """動画・音声関連のAPIルートを登録する。"""


    @api_bp.route("/api/media/search", methods=["GET"])
    def search_local_media():
        """タイトル・YouTubeチャンネル名・タグからローカルメディアを検索する。"""
        keyword = (request.args.get("q") or "").strip()
        media_type = (request.args.get("type") or "default").strip().lower()
        if not keyword:
            return success(data=[])
        if media_type not in ("default", "video", "audio"):
            return error("type must be default, video, or audio", 400)

        try:
            from myutils.youtube_api.youtube_db import YouTubeDB

            cache_db = YouTubeDB()
            normalized_keyword = keyword.casefold()
            matched_channel_ids = set()

            # チャンネル名とタグはどちらも部分一致で検索する。
            for channel in cache_db.list_all_channels():
                channel_id = channel.get("channel_id")
                if not channel_id:
                    continue

                channel_title = (
                    channel.get("channel_title")
                    or channel.get("channel_name")
                    or ""
                )
                channel_name_matches = (
                    normalized_keyword in str(channel_title).casefold()
                )
                tags = channel.get("tags") or []
                tag_matches = any(
                    isinstance(tag, str)
                    and normalized_keyword in tag.casefold()
                    for tag in tags
                )
                if channel_name_matches or tag_matches:
                    matched_channel_ids.add(channel_id)

            cached_video_ids = set()
            if matched_channel_ids:
                channel_ids = sorted(matched_channel_ids)
                total = cache_db.count_videos(channel_ids=channel_ids)
                if total:
                    cached_videos = cache_db.list_video_details(
                        limit=total,
                        offset=0,
                        channel_ids=channel_ids,
                        sort_by="published_at",
                        sort_order="desc",
                    )
                    cached_video_ids = {
                        video.get("video_id")
                        for video in cached_videos
                        if video.get("video_id")
                    }

            # YouTube Cache上の動画IDは、ローカルDBにも存在するものだけを採用する。
            models = []
            if media_type in ("default", "video"):
                models.append((VideoDataModel, "video"))
            if media_type in ("default", "audio"):
                models.append((MusicDataModel, "audio"))

            data = []
            for model, item_type in models:
                conditions = [model.original_name.ilike(f"%{keyword}%")]
                if cached_video_ids:
                    conditions.append(model.id.in_(cached_video_ids))

                local_items = (
                    db.session.query(model)
                    .filter(or_(*conditions))
                    .all()
                )
                data.extend(
                    _format_media_item(item, item_type)
                    for item in local_items
                )

            data.sort(
                key=lambda item: (
                    os.path.normpath(item["dirpath"]).casefold(),
                    (item["filetitle"] or "").casefold(),
                )
            )
            thumbnail_urls = _get_media_thumbnail_urls(
                item["id"] for item in data
            )
            for item in data:
                item["thumbnail_url"] = thumbnail_urls.get(item["id"])

            return success(data=data)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return error(str(exc), 500)

    @api_bp.route("/api/media/thumbnails/<path:filename>", methods=["GET"])
    def get_local_media_thumbnail(filename):
        thumbnail_dir = os.getenv("THUMBNAIL_DIR")
        allowed_extensions = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
        if not thumbnail_dir or os.path.basename(filename) != filename:
            return error("Thumbnail not found", 404)

        root = Path(thumbnail_dir).resolve()
        target = (root / filename).resolve()
        if target.parent != root or target.suffix.lower() not in allowed_extensions or not target.is_file():
            return error("Thumbnail not found", 404)

        return send_from_directory(str(root), filename)


    @api_bp.route("/api/videos", methods=["GET"])
    def get_videos():
        locale.setlocale(
            locale.LC_COLLATE,
            "ja_JP.UTF-8",
        )

        videos = (
            db.session
            .query(VideoDataModel)
            .order_by(VideoDataModel.path)
            .all()
        )

        videos.sort(
            key=lambda v: (
                os.path.normpath(
                    os.path.dirname(v.path)
                ),
                locale.strxfrm(v.original_name),
            )
        )

        data = [_format_media_item(v, "video") for v in videos]
        thumbnail_urls = _get_media_thumbnail_urls(item["id"] for item in data)
        for item in data:
            item["thumbnail_url"] = thumbnail_urls.get(item["id"])

        return success(data=data)

    @api_bp.route("/api/videos/<video_id>/info", methods=["GET"])
    def get_video(video_id):
        video = VideoDataModel.query.get(video_id)

        if not video:
            return error("Video not found", 404)

        try:
            _register_exercise_watch_comment(video_id, "video")
        except Exception:
            # 視聴日コメントの登録失敗でローカル動画の再生を妨げない。
            import traceback
            traceback.print_exc()
            db.session.rollback()

        data = _format_media_item(video, "video")
        data["thumbnail_url"] = _get_media_thumbnail_url(video_id)

        return success(data=data)

    @api_bp.route(
        "/api/videos/<video_id>/stream",
        methods=["GET"],
    )
    def stream_video(video_id):
        video = VideoDataModel.query.get_or_404(
            video_id
        )

        directory = os.path.dirname(video.path)
        filename = video.new_name

        return send_from_directory(
            directory,
            filename,
        )

    @api_bp.route("/api/musics", methods=["GET"])
    def get_musics():
        locale.setlocale(
            locale.LC_COLLATE,
            "ja_JP.UTF-8",
        )

        musics = (
            db.session
            .query(MusicDataModel)
            .order_by(MusicDataModel.path)
            .all()
        )

        musics.sort(
            key=lambda m: (
                os.path.normpath(
                    os.path.dirname(m.path)
                ),
                locale.strxfrm(m.original_name),
            )
        )

        data = [_format_media_item(m, "audio") for m in musics]
        thumbnail_urls = _get_media_thumbnail_urls(item["id"] for item in data)
        for item in data:
            item["thumbnail_url"] = thumbnail_urls.get(item["id"])

        return success(data=data)
    
    @api_bp.route(
        "/api/musics/<music_id>/info",
        methods=["GET"],
    )
    def get_music(music_id):
        music = MusicDataModel.query.get(music_id)

        if not music:
            return error("Music not found", 404)

        try:
            _register_exercise_watch_comment(music_id, "audio")
        except Exception:
            # 視聴日コメントの登録失敗で音声の再生を妨げない。
            import traceback
            traceback.print_exc()
            db.session.rollback()

        data = _format_media_item(music, "audio")
        data["thumbnail_url"] = _get_media_thumbnail_url(music_id)

        return success(data=data)

    @api_bp.route(
        "/api/musics/<music_id>/stream",
        methods=["GET"],
    )
    def stream_music(music_id):
        music = MusicDataModel.query.get_or_404(
            music_id
        )

        directory = os.path.dirname(music.path)
        filename = music.new_name

        return send_from_directory(
            directory,
            filename,
        )

    @api_bp.route(
        "/api/videos/<video_id>/original-name",
        methods=["PATCH"],
    )
    def update_video_original_name(video_id):
        data = request.get_json()

        if not data or "original_name" not in data:
            return error(
                "original_name is required",
                400,
            )

        original_name = data["original_name"]

        if not isinstance(original_name, str) or not original_name.strip():
            return error(
                "original_name must not be empty",
                400,
            )

        video = db.session.get(VideoDataModel, video_id)

        if video is None:
            return error(
                "Video not found",
                404,
            )

        video.original_name = original_name
        db.session.commit()

        return success(
            data=video.to_dict(),
        )


    @api_bp.route(
        "/api/musics/<music_id>/original-name",
        methods=["PATCH"],
    )
    def update_music_original_name(music_id):
        data = request.get_json()

        if not data or "original_name" not in data:
            return error(
                "original_name is required",
                400,
            )

        original_name = data["original_name"]

        if not isinstance(original_name, str) or not original_name.strip():
            return error(
                "original_name must not be empty",
                400,
            )

        music = db.session.get(MusicDataModel, music_id)

        if music is None:
            return error(
                "Music not found",
                404,
            )

        music.original_name = original_name
        db.session.commit()

        return success(
            data=music.to_dict(),
        )

    @api_bp.route("/api/reset/media", methods=["GET"])
    def reset_medias_id():
        for base_path in MEDIA_BASE_PATHS:
            rename_videos_and_save_metadata(base_path)
            rename_musics_and_save_metadata(base_path)

        remove_nonexistent_files_from_db()
        remove_nonexistent_audio_files_from_db()

        return success(
            message="メディアメタデータをリセットしました",
        )
