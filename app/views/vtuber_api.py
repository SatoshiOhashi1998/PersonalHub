"""VTuber master-data and channel content API routes."""

import traceback

from app.utils.api_response import error, success
from app.vtuber.csv_service import load_vtubers
from app.youtube.youtube_api import fetch_channel_youtube_videos


def _get_vtubers():
    try:
        return load_vtubers(), None
    except FileNotFoundError as exc:
        return None, error(str(exc), 503)
    except (OSError, UnicodeError, ValueError) as exc:
        return None, error(f"VTuber CSVの読み込みに失敗しました: {exc}", 500)


def register_vtuber_routes(api_bp):
    """Register VTuber routes on the shared API blueprint."""

    @api_bp.route("/api/vtubers", methods=["GET"])
    def get_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success([item for item in records if item["enabled"]])

    @api_bp.route("/api/vtubers/all", methods=["GET"])
    def get_all_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success(records)

    @api_bp.route("/api/vtubers/favorites", methods=["GET"])
    def get_favorite_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success([
            item for item in records if item["enabled"] and item["favorite"]
        ])

    @api_bp.route("/api/vtubers/<int:vtuber_id>", methods=["GET"])
    def get_vtuber(vtuber_id):
        records, failure = _get_vtubers()
        if failure:
            return failure
        vtuber = next((item for item in records if item["id"] == vtuber_id), None)
        if vtuber is None:
            return error("VTuber not found", 404)
        return success(vtuber)

    @api_bp.route("/api/vtubers/<int:vtuber_id>/youtube/videos", methods=["GET"])
    def get_vtuber_youtube_videos(vtuber_id):
        records, failure = _get_vtubers()
        if failure:
            return failure

        vtuber = next(
            (
                item for item in records
                if item["id"] == vtuber_id and item["enabled"]
            ),
            None,
        )
        if vtuber is None:
            return error("VTuber not found", 404)

        channel_id = (vtuber.get("youtube_id") or "").strip()
        if not channel_id:
            return error("このVTuberにはYouTubeチャンネルが登録されていません。", 404)

        try:
            videos = fetch_channel_youtube_videos(channel_id)
            return success(videos)
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            traceback.print_exc()
            return error(f"YouTube動画の取得に失敗しました: {exc}", 502)
