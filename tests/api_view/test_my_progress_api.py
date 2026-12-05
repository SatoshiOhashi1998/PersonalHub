from datetime import datetime
from unittest.mock import patch

from app.models import Comment, db


def _create_watch_comment(video_id, content):
    comment = Comment(
        video_id=video_id,
        author="ゲスト",
        media_type="youtube",
        content=content,
        created_at=datetime(2026, 12, 5, 12, 0, 0),
    )
    db.session.add(comment)
    db.session.commit()
    return comment


def _fake_cache():
    channels = [
        {
            "channel_id": "channel1",
            "channel_title": "Test Channel",
            "video_count": 1,
            "tags": ["運動", "健康"],
        }
    ]
    videos = [
        {
            "video_id": "video1",
            "title": "Test Video",
            "channel_id": "channel1",
            "channel_title": "Test Channel",
            "published_at": "2026-11-01T00:00:00Z",
            "duration": 120,
            "thumbnail_high": "https://example.com/thumb.jpg",
            "thumbnail_medium": None,
            "thumbnail_default": None,
        }
    ]

    class FakeYouTubeDB:
        def list_all_channels(self):
            return channels

        def list_channel_ids_by_tag(self, tag):
            return ["channel1"] if tag in ("運動", "健康") else []

        def count_videos(self, **kwargs):
            return 1 if kwargs.get("channel_ids") else 1

        def list_video_details(self, **kwargs):
            return videos

        def get_video_details_by_id(self, video_id):
            return videos[0] if video_id == "video1" else None

    return FakeYouTubeDB


def test_my_progress_youtube_overview_counts_overlapping_tags(client):
    _create_watch_comment("video1", "視聴日: 2026-12-01 2回")
    fake_db = _fake_cache()

    with patch("myutils.youtube_api.youtube_db.YouTubeDB", fake_db):
        response = client.get(
            "/api/my-progress/youtube?start=2026-12-01&end=2026-12-07"
        )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["summary"]["view_count"] == 2
    assert data["summary"]["estimated_watch_seconds"] == 240
    assert data["summary"]["watched_video_count"] == 1
    assert data["tags"] == [
        {
            "tag": "健康",
            "channel_count": 1,
            "video_count": 1,
            "view_count": 2,
            "estimated_watch_seconds": 240,
            "watched_video_count": 1,
            "watched_days": 1,
            "unknown_duration_view_count": 0,
        },
        {
            "tag": "運動",
            "channel_count": 1,
            "video_count": 1,
            "view_count": 2,
            "estimated_watch_seconds": 240,
            "watched_video_count": 1,
            "watched_days": 1,
            "unknown_duration_view_count": 0,
        },
    ]


def test_my_progress_youtube_tag_includes_thumbnail_and_daily_views(client):
    _create_watch_comment("video1", "視聴日: 2026-12-01")
    _create_watch_comment("video1", "視聴日: 2026-12-03 3回")
    fake_db = _fake_cache()

    with patch("myutils.youtube_api.youtube_db.YouTubeDB", fake_db):
        response = client.get(
            "/api/my-progress/youtube/tags/運動"
            "?start=2026-12-01&end=2026-12-07"
        )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["summary"]["view_count"] == 4
    assert data["videos"][0]["thumbnail_url"] == "https://example.com/thumb.jpg"
    assert data["videos"][0]["duration_seconds"] == 120
    assert data["videos"][0]["daily"] == [
        {"date": "2026-12-01", "view_count": 1},
        {"date": "2026-12-03", "view_count": 3},
    ]


def test_my_progress_youtube_video_detail(client):
    _create_watch_comment("video1", "視聴日: 2026-12-05 2回")
    fake_db = _fake_cache()

    with patch("myutils.youtube_api.youtube_db.YouTubeDB", fake_db):
        response = client.get(
            "/api/my-progress/youtube/videos/video1"
            "?start=2026-12-01&end=2026-12-07"
        )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["video"]["view_count"] == 2
    assert data["daily"] == [
        {
            "date": "2026-12-05",
            "view_count": 2,
            "estimated_watch_seconds": 240,
        }
    ]


def test_my_progress_youtube_requires_valid_period(client):
    response = client.get("/api/my-progress/youtube?start=2026-12-01")
    assert response.status_code == 400
    assert "start and end are required" in response.get_json()["error"]

    response = client.get(
        "/api/my-progress/youtube?start=2026-12-08&end=2026-12-01"
    )
    assert response.status_code == 400
    assert "before or equal" in response.get_json()["error"]


def test_my_progress_youtube_excludes_out_of_range_and_non_watch_comments(client):
    _create_watch_comment("video1", "視聴日: 2026-11-30")
    _create_watch_comment("video1", "通常コメント")
    fake_db = _fake_cache()

    with patch("myutils.youtube_api.youtube_db.YouTubeDB", fake_db):
        response = client.get(
            "/api/my-progress/youtube?start=2026-12-01&end=2026-12-07"
        )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["summary"]["view_count"] == 0
    assert data["summary"]["estimated_watch_seconds"] == 0
