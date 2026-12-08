from flask import request
from sqlalchemy import or_

from app.models import MediaPlaylist, MediaPlaylistItem, MusicDataModel, VideoDataModel, db
from app.utils.api_response import success, error


def _find_media(media_id, media_type):
    model = VideoDataModel if media_type == "video" else MusicDataModel
    item = db.session.get(model, media_id)
    if item is None:
        item = model.query.filter(
            or_(model.new_name == media_id, model.new_name.like(f"{media_id}.%"))
        ).first()
    return item


def _serialize_item(entry):
    media = _find_media(entry.media_id, entry.media_type)
    if media is None:
        return None
    from app.views.media_api import _format_media_item, _get_media_thumbnail_url
    data = _format_media_item(media, entry.media_type)
    data["thumbnail_url"] = _get_media_thumbnail_url(data["id"])
    data["position"] = entry.position
    data["playlist_item_id"] = entry.id
    return data


def _serialize_playlist(playlist, include_items=True):
    items = []
    if include_items:
        items = [
            data for entry in playlist.items
            if (data := _serialize_item(entry)) is not None
        ]
    return {
        "id": playlist.id,
        "name": playlist.name,
        "item_count": len(items) if include_items else len(playlist.items),
        "items": items if include_items else None,
        "created_at": playlist.created_at.isoformat() if playlist.created_at else None,
        "updated_at": playlist.updated_at.isoformat() if playlist.updated_at else None,
    }


def register_media_playlist_routes(api_bp):
    """ローカル動画・音声プレイリストAPI。YouTube公式プレイリストとは独立。"""

    @api_bp.route("/api/media/playlists", methods=["GET"])
    def list_media_playlists():
        playlists = MediaPlaylist.query.order_by(MediaPlaylist.updated_at.desc(), MediaPlaylist.id.desc()).all()
        return success(data=[_serialize_playlist(item, include_items=False) for item in playlists])

    @api_bp.route("/api/media/playlists", methods=["POST"])
    def create_media_playlist():
        payload = request.get_json(silent=True) or {}
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            return error("name is required", 400)
        playlist = MediaPlaylist(name=name.strip())
        db.session.add(playlist)
        db.session.commit()
        return success(data=_serialize_playlist(playlist), message="プレイリストを作成しました")

    @api_bp.route("/api/media/playlists/<int:playlist_id>", methods=["GET"])
    def get_media_playlist(playlist_id):
        playlist = db.session.get(MediaPlaylist, playlist_id)
        if playlist is None:
            return error("Playlist not found", 404)
        return success(data=_serialize_playlist(playlist))

    @api_bp.route("/api/media/playlists/<int:playlist_id>", methods=["PATCH"])
    def rename_media_playlist(playlist_id):
        playlist = db.session.get(MediaPlaylist, playlist_id)
        if playlist is None:
            return error("Playlist not found", 404)
        payload = request.get_json(silent=True) or {}
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            return error("name is required", 400)
        playlist.name = name.strip()
        db.session.commit()
        return success(data=_serialize_playlist(playlist))

    @api_bp.route("/api/media/playlists/<int:playlist_id>", methods=["DELETE"])
    def delete_media_playlist(playlist_id):
        playlist = db.session.get(MediaPlaylist, playlist_id)
        if playlist is None:
            return error("Playlist not found", 404)
        db.session.delete(playlist)
        db.session.commit()
        return success(message="プレイリストを削除しました")

    @api_bp.route("/api/media/playlists/<int:playlist_id>/items", methods=["POST"])
    def add_media_playlist_item(playlist_id):
        playlist = db.session.get(MediaPlaylist, playlist_id)
        if playlist is None:
            return error("Playlist not found", 404)
        payload = request.get_json(silent=True) or {}
        media_id = payload.get("media_id")
        media_type = payload.get("media_type")
        if not isinstance(media_id, str) or not media_id.strip():
            return error("media_id is required", 400)
        if media_type not in ("video", "audio"):
            return error("media_type must be video or audio", 400)
        media_id = media_id.strip()
        if _find_media(media_id, media_type) is None:
            return error("Media not found", 404)
        exists = MediaPlaylistItem.query.filter_by(
            playlist_id=playlist_id, media_id=media_id, media_type=media_type
        ).first()
        if exists:
            return error("Media is already in this playlist", 409)
        entry = MediaPlaylistItem(
            playlist_id=playlist_id, media_id=media_id,
            media_type=media_type, position=len(playlist.items),
        )
        db.session.add(entry)
        db.session.commit()
        return success(data=_serialize_playlist(playlist))

    @api_bp.route("/api/media/playlists/<int:playlist_id>/items/<int:item_id>", methods=["DELETE"])
    def remove_media_playlist_item(playlist_id, item_id):
        entry = MediaPlaylistItem.query.filter_by(id=item_id, playlist_id=playlist_id).first()
        if entry is None:
            return error("Playlist item not found", 404)
        db.session.delete(entry)
        db.session.flush()
        remaining = MediaPlaylistItem.query.filter_by(playlist_id=playlist_id).order_by(MediaPlaylistItem.position).all()
        for index, item in enumerate(remaining):
            item.position = -(index + 1)
        db.session.flush()
        for index, item in enumerate(remaining):
            item.position = index
        db.session.commit()
        return success(data=_serialize_playlist(db.session.get(MediaPlaylist, playlist_id)))

    @api_bp.route("/api/media/playlists/<int:playlist_id>/items", methods=["PUT"])
    def reorder_media_playlist_items(playlist_id):
        playlist = db.session.get(MediaPlaylist, playlist_id)
        if playlist is None:
            return error("Playlist not found", 404)
        payload = request.get_json(silent=True) or {}
        item_ids = payload.get("item_ids")
        if not isinstance(item_ids, list) or any(not isinstance(value, int) for value in item_ids):
            return error("item_ids must be an array of integers", 400)
        entries = MediaPlaylistItem.query.filter_by(playlist_id=playlist_id).all()
        by_id = {entry.id: entry for entry in entries}
        if len(item_ids) != len(entries) or len(set(item_ids)) != len(item_ids) or set(item_ids) != set(by_id):
            return error("item_ids must contain every playlist item exactly once", 400)
        for index, entry_id in enumerate(item_ids):
            by_id[entry_id].position = -(index + 1)
        db.session.flush()
        for index, entry_id in enumerate(item_ids):
            by_id[entry_id].position = index
        db.session.commit()
        return success(data=_serialize_playlist(playlist))
