from app import db
from app.models import MediaPlaylist, MediaPlaylistItem, MusicDataModel, VideoDataModel


def _media(model, media_id, filename, title):
    item = model(id=media_id, new_name=filename, path=filename, original_name=title)
    db.session.add(item)
    db.session.commit()
    return item


def test_local_media_playlist_crud_and_mixed_items(client, monkeypatch):
    from app.views import media_api
    monkeypatch.setattr(media_api, "_get_media_thumbnail_url", lambda _media_id: None)
    _media(VideoDataModel, "video-one", "video-one.mp4", "Video One")
    _media(MusicDataModel, "audio-one", "audio-one.mp3", "Audio One")

    created = client.post("/api/media/playlists", json={"name": "Favorites"})
    assert created.status_code == 200
    playlist_id = created.get_json()["data"]["id"]

    for media_id, media_type in (("video-one", "video"), ("audio-one", "audio")):
        response = client.post(
            f"/api/media/playlists/{playlist_id}/items",
            json={"media_id": media_id, "media_type": media_type},
        )
        assert response.status_code == 200

    detail = client.get(f"/api/media/playlists/{playlist_id}").get_json()["data"]
    assert [item["type"] for item in detail["items"]] == ["video", "audio"]
    assert [item["filetitle"] for item in detail["items"]] == ["Video One", "Audio One"]
    first_item_id = detail["items"][0]["playlist_item_id"]
    second_item_id = detail["items"][1]["playlist_item_id"]

    duplicate = client.post(
        f"/api/media/playlists/{playlist_id}/items",
        json={"media_id": "video-one", "media_type": "video"},
    )
    assert duplicate.status_code == 409

    reordered = client.put(
        f"/api/media/playlists/{playlist_id}/items",
        json={"item_ids": [second_item_id, first_item_id]},
    )
    assert reordered.status_code == 200
    assert [item["type"] for item in reordered.get_json()["data"]["items"]] == ["audio", "video"]

    renamed = client.patch(
        f"/api/media/playlists/{playlist_id}", json={"name": "Renamed"}
    )
    assert renamed.get_json()["data"]["name"] == "Renamed"

    deleted = client.delete(f"/api/media/playlists/{playlist_id}")
    assert deleted.status_code == 200
    assert db.session.get(MediaPlaylist, playlist_id) is None
    assert MediaPlaylistItem.query.filter_by(playlist_id=playlist_id).count() == 0
    assert db.session.get(VideoDataModel, "video-one") is not None
    assert db.session.get(MusicDataModel, "audio-one") is not None


def test_local_media_playlist_validates_item_type_and_missing_media(client):
    created = client.post("/api/media/playlists", json={"name": "Test"}).get_json()["data"]
    playlist_id = created["id"]

    invalid_type = client.post(
        f"/api/media/playlists/{playlist_id}/items",
        json={"media_id": "missing", "media_type": "youtube"},
    )
    assert invalid_type.status_code == 400

    missing = client.post(
        f"/api/media/playlists/{playlist_id}/items",
        json={"media_id": "missing", "media_type": "video"},
    )
    assert missing.status_code == 404
