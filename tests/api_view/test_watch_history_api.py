from datetime import datetime
from unittest.mock import patch

from app.models import Comment, db


def test_watch_history_returns_grouped_videos_for_date_range(client):
    db.session.add_all([
        Comment(
            video_id="video-a",
            author="PersonalHub",
            media_type="youtube",
            content="視聴日: 2026-12-18",
            created_at=datetime(2026, 12, 18, 10, 0, 0),
        ),
        Comment(
            video_id="video-a",
            author="PersonalHub",
            media_type="youtube",
            content="視聴日: 2026-12-19 2回",
            created_at=datetime(2026, 12, 19, 10, 0, 0),
        ),
        Comment(
            video_id="video-b",
            author="PersonalHub",
            media_type="youtube",
            content="視聴日: 2026-11-30",
            created_at=datetime(2026, 11, 30, 10, 0, 0),
        ),
    ])
    db.session.commit()

    class FakeYouTubeDB:
        def get_video_details_by_id(self, video_id):
            return {"video_id": video_id, "title": f"Title {video_id}"}

    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=FakeYouTubeDB(),
    ):
        response = client.get(
            "/api/database/watch-history?from=2026-12-01&to=2026-12-20"
        )

    assert response.status_code == 200
    items = response.get_json()["data"]
    assert len(items) == 1
    assert items[0]["videoId"] == "video-a"
    assert items[0]["dates"] == ["2026-12-19", "2026-12-18"]
    assert items[0]["latestDate"] == "2026-12-19"
    assert items[0]["video"]["title"] == "Title video-a"


def test_watch_history_rejects_invalid_date_range(client):
    response = client.get(
        "/api/database/watch-history?from=2026-12-20&to=2026-12-01"
    )
    assert response.status_code == 400


def test_watch_history_requires_valid_date_parameters(client):
    response = client.get(
        "/api/database/watch-history?from=not-a-date&to=2026-12-20"
    )
    assert response.status_code == 400



def test_watch_history_can_filter_by_video_id(client):
    db.session.add_all([
        Comment(
            video_id="video-a",
            author="PersonalHub",
            media_type="youtube",
            content="視聴日: 2026-12-18",
            created_at=datetime(2026, 12, 18, 10, 0, 0),
        ),
        Comment(
            video_id="video-b",
            author="PersonalHub",
            media_type="youtube",
            content="視聴日: 2026-12-19",
            created_at=datetime(2026, 12, 19, 10, 0, 0),
        ),
    ])
    db.session.commit()

    class FakeYouTubeDB:
        def get_video_details_by_id(self, video_id):
            return {"video_id": video_id, "title": f"Title {video_id}"}

    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=FakeYouTubeDB(),
    ):
        response = client.get(
            "/api/database/watch-history?from=2026-12-01&to=2026-12-20&video_id=video-a"
        )

    assert response.status_code == 200
    items = response.get_json()["data"]
    assert len(items) == 1
    assert items[0]["videoId"] == "video-a"
    assert items[0]["dates"] == ["2026-12-18"]
