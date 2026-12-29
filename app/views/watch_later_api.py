from datetime import datetime, timezone

from flask import request
from sqlalchemy.exc import IntegrityError

from app.models import WatchLaterVideo, db
from app.utils.api_response import success, error


def _normalize_video(payload):
    if not isinstance(payload, dict):
        return None
    video_id = payload.get("videoId")
    if not isinstance(video_id, str) or not video_id.strip() or len(video_id.strip()) > 32:
        return None
    added_at = payload.get("addedAt")
    if not isinstance(added_at, str) or not added_at.strip():
        added_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "video_id": video_id.strip(),
        "title": payload.get("title") if isinstance(payload.get("title"), str) and payload.get("title").strip() else "タイトル不明",
        "channel_name": payload.get("channelName") if isinstance(payload.get("channelName"), str) else "",
        "thumbnail_url": payload.get("thumbnailUrl") if isinstance(payload.get("thumbnailUrl"), str) else "",
        "video_url": payload.get("videoUrl") if isinstance(payload.get("videoUrl"), str) else "",
        "added_at": added_at.strip(),
    }


def register_watch_later_routes(api_bp):
    """Shared persistent watch-later API for V-Portal and DataManager."""

    @api_bp.route("/api/watch-later", methods=["GET"])
    def list_watch_later_videos():
        videos = WatchLaterVideo.query.order_by(WatchLaterVideo.added_at.desc(), WatchLaterVideo.video_id.asc()).all()
        return success(data=[video.to_dict() for video in videos])

    @api_bp.route("/api/watch-later", methods=["POST"])
    def add_watch_later_videos():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return error("JSON object is required", 400)
        raw_videos = payload.get("videos")
        if raw_videos is None:
            raw_videos = [payload]
        if not isinstance(raw_videos, list):
            return error("videos must be an array", 400)

        normalized = [_normalize_video(item) for item in raw_videos]
        if any(item is None for item in normalized):
            return error("Every video must have a valid videoId (maximum 32 characters)", 400)

        # De-duplicate a legacy payload before adding pending ORM objects.
        unique_videos = []
        seen_ids = set()
        for item in normalized:
            if item["video_id"] not in seen_ids:
                unique_videos.append(item)
                seen_ids.add(item["video_id"])

        inserted = 0
        try:
            for item in unique_videos:
                if db.session.get(WatchLaterVideo, item["video_id"]) is not None:
                    continue
                db.session.add(WatchLaterVideo(**item))
                inserted += 1
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            for item in unique_videos:
                if db.session.get(WatchLaterVideo, item["video_id"]) is None:
                    db.session.add(WatchLaterVideo(**item))
            db.session.commit()

        videos = WatchLaterVideo.query.order_by(WatchLaterVideo.added_at.desc(), WatchLaterVideo.video_id.asc()).all()
        return success(data={"videos": [video.to_dict() for video in videos], "inserted": inserted})

    @api_bp.route("/api/watch-later/<string:video_id>", methods=["DELETE"])
    def remove_watch_later_video(video_id):
        video = db.session.get(WatchLaterVideo, video_id)
        if video is None:
            return error("Watch-later video not found", 404)
        db.session.delete(video)
        db.session.commit()
        return success(message="あとでみるから削除しました")
