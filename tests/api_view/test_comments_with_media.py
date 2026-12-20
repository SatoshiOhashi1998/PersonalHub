from unittest.mock import patch

from app import db
from app.models import Comment, MusicDataModel, VideoDataModel


def test_comments_with_media_returns_titles_and_newest_first(client):
    db.session.add_all([
        VideoDataModel(
            id="video-1",
            new_name="video-1.mp4",
            path="D:/videos/video-1.mp4",
            original_name="Local video title",
        ),
        MusicDataModel(
            id="audio-1",
            new_name="audio-1.mp3",
            path="D:/music/audio-1.mp3",
            original_name="Local audio title",
        ),
        Comment(
            video_id="video-1",
            media_type="type-video",
            content="video comment",
        ),
        Comment(
            video_id="audio-1",
            media_type="type-audio",
            content="audio comment",
        ),
        Comment(
            video_id="youtube-1",
            media_type="type-youtube",
            content="youtube comment",
        ),
    ])
    db.session.commit()

    cache_db = type("FakeYouTubeDB", (), {
        "get_video_details_by_id": lambda self, video_id: {
            "video_id": video_id,
            "title": "YouTube cached title",
        },
    })()
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/database/comments/with-media")

    assert response.status_code == 200
    items = response.get_json()["data"]
    assert [item["content"] for item in items] == [
        "youtube comment",
        "audio comment",
        "video comment",
    ]
    titles = {item["content"]: item["media_title"] for item in items}
    assert titles == {
        "video comment": "Local video title",
        "audio comment": "Local audio title",
        "youtube comment": "YouTube cached title",
    }


def test_comments_with_media_returns_null_when_title_is_missing(client):
    db.session.add(Comment(
        video_id="missing-video",
        media_type="video",
        content="comment without media",
    ))
    db.session.commit()

    response = client.get("/api/database/comments/with-media")

    assert response.status_code == 200
    item = response.get_json()["data"][0]
    assert item["media_title"] is None
