from app import db
from app.models import WatchLaterVideo


def _video(video_id, title="Test video", added_at="2026-12-01T12:00:00.000Z"):
    return {
        "videoId": video_id,
        "title": title,
        "channelName": "Channel",
        "thumbnailUrl": "https://example.com/thumb.jpg",
        "videoUrl": f"https://www.youtube.com/watch?v={video_id}",
        "addedAt": added_at,
    }


def test_watch_later_import_is_idempotent_and_preserves_added_at(client):
    response = client.post("/api/watch-later", json={"videos": [
        _video("video-one", added_at="2026-11-30T10:00:00.000Z"),
        _video("video-two", added_at="2026-12-01T10:00:00.000Z"),
    ]})
    assert response.status_code == 200
    assert response.get_json()["data"]["inserted"] == 2

    repeated = client.post("/api/watch-later", json={"videos": [
        _video("video-one", title="Updated title", added_at="2026-12-02T10:00:00.000Z"),
    ]})
    assert repeated.status_code == 200
    assert repeated.get_json()["data"]["inserted"] == 0

    listed = client.get("/api/watch-later")
    videos = listed.get_json()["data"]
    assert [item["videoId"] for item in videos] == ["video-two", "video-one"]
    original = next(item for item in videos if item["videoId"] == "video-one")
    assert original["addedAt"] == "2026-11-30T10:00:00.000Z"
    assert original["title"] == "Test video"


def test_watch_later_single_add_validation_and_delete(client):
    invalid = client.post("/api/watch-later", json={"title": "Missing ID"})
    assert invalid.status_code == 400

    added = client.post("/api/watch-later", json=_video("video-one"))
    assert added.status_code == 200
    assert len(added.get_json()["data"]["videos"]) == 1

    deleted = client.delete("/api/watch-later/video-one")
    assert deleted.status_code == 200
    assert db.session.get(WatchLaterVideo, "video-one") is None

    missing = client.delete("/api/watch-later/video-one")
    assert missing.status_code == 404
