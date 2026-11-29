"""VTuber master-data and channel content API routes."""

import traceback

from flask import request

from app.utils.api_response import error, success
from app.vtuber.csv_service import load_vtubers
from app.youtube.youtube_api import (
    fetch_channel_youtube_videos,
    fetch_youtube_channel_info,
)


def _get_vtubers():
    try:
        return load_vtubers(), None
    except FileNotFoundError as exc:
        return None, error(str(exc), 503)
    except (OSError, UnicodeError, ValueError) as exc:
        return None, error(f"VTuber CSVの読み込みに失敗しました: {exc}", 500)


def _attach_youtube_channel_info(vtuber):
    """Add cached channel title/icon metadata without breaking the VTuber list."""
    result = dict(vtuber)
    result["youtube_thumbnail"] = None
    result["youtube_channel_title"] = ""

    channel_id = (vtuber.get("youtube_id") or "").strip()
    if not channel_id:
        return result

    try:
        metadata = fetch_youtube_channel_info(channel_id)
        if metadata:
            result.update(metadata)
    except Exception:
        # Channel metadata is supplementary; a YouTube API failure must not
        # prevent the master VTuber list from being displayed.
        traceback.print_exc()

    return result


def register_vtuber_routes(api_bp):
    """Register VTuber routes on the shared API blueprint."""

    @api_bp.route("/api/vtubers", methods=["GET"])
    def get_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success([
            _attach_youtube_channel_info(item)
            for item in records if item["enabled"]
        ])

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
            _attach_youtube_channel_info(item)
            for item in records if item["enabled"] and item["favorite"]
        ])

    @api_bp.route("/api/vtubers/<int:vtuber_id>", methods=["GET"])
    def get_vtuber(vtuber_id):
        records, failure = _get_vtubers()
        if failure:
            return failure
        vtuber = next((item for item in records if item["id"] == vtuber_id), None)
        if vtuber is None:
            return error("VTuber not found", 404)
        return success(_attach_youtube_channel_info(vtuber))

    @api_bp.route("/api/vtubers/youtube/videos", methods=["GET"])
    def get_all_vtuber_youtube_videos():
        """Return videos across enabled VTubers, using each channel's cache."""
        records, failure = _get_vtubers()
        if failure:
            return failure

        force_refresh = request.args.get("refresh") == "1"
        videos = []
        errors = []
        refreshed_channels = set()

        for vtuber in records:
            if not vtuber["enabled"]:
                continue

            channel_id = (vtuber.get("youtube_id") or "").strip()
            if not channel_id:
                continue

            try:
                # Avoid refreshing the same channel more than once in a single request.
                refresh_this_channel = force_refresh and channel_id not in refreshed_channels
                channel_videos = fetch_channel_youtube_videos(
                    channel_id,
                    force_refresh=refresh_this_channel,
                )
                refreshed_channels.add(channel_id)

                for video in channel_videos:
                    videos.append({
                        **video,
                        "vtuber_id": vtuber["id"],
                        "vtuber_name": vtuber["name"],
                        "group": vtuber.get("group", ""),
                        "favorite": vtuber.get("favorite", False),
                    })
            except Exception as exc:
                traceback.print_exc()
                errors.append({
                    "vtuber_id": vtuber["id"],
                    "vtuber_name": vtuber["name"],
                    "error": str(exc),
                })

        return success({"videos": videos, "errors": errors})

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
            videos = fetch_channel_youtube_videos(
                channel_id,
                force_refresh=request.args.get("refresh") == "1",
            )
            return success(videos)
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            traceback.print_exc()
            return error(f"YouTube動画の取得に失敗しました: {exc}", 502)
