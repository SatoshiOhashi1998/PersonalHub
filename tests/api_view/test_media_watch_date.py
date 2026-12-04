from types import SimpleNamespace
from unittest.mock import patch

from app.models import MusicDataModel, VideoDataModel, db


def test_exercise_tagged_cached_video_registers_watch_comment():
    cache_db = SimpleNamespace(
        get_video_details_by_id=lambda video_id: {
            "video_id": video_id,
            "channel_id": "UC123",
        },
        get_channel_tags=lambda channel_id: ["運動", "お気に入り"],
    )
    with (
        patch("myutils.youtube_api.youtube_db.YouTubeDB", return_value=cache_db),
        patch(
            "app.views.youtube_api_view.register_watch_comment",
            return_value=True,
        ) as register,
    ):
        from app.views.media_api import _register_exercise_watch_comment

        assert _register_exercise_watch_comment("youtube-id", "video") is True

    register.assert_called_once_with("youtube-id", media_type="video")


def test_non_exercise_or_uncached_video_does_not_register_watch_comment():
    cache_db = SimpleNamespace(
        get_video_details_by_id=lambda video_id: {
            "video_id": video_id,
            "channel_id": "UC123",
        },
        get_channel_tags=lambda channel_id: ["音楽"],
    )
    with (
        patch("myutils.youtube_api.youtube_db.YouTubeDB", return_value=cache_db),
        patch("app.views.youtube_api_view.register_watch_comment") as register,
    ):
        from app.views.media_api import _register_exercise_watch_comment

        assert _register_exercise_watch_comment("youtube-id", "audio") is False

    register.assert_not_called()


def test_uncached_video_does_not_query_channel_tags_or_register():
    cache_db = SimpleNamespace(
        get_video_details_by_id=lambda video_id: None,
        get_channel_tags=lambda channel_id: [],
    )
    with (
        patch("myutils.youtube_api.youtube_db.YouTubeDB", return_value=cache_db),
        patch("app.views.youtube_api_view.register_watch_comment") as register,
    ):
        from app.views.media_api import _register_exercise_watch_comment

        assert _register_exercise_watch_comment("unknown-id", "video") is False

    register.assert_not_called()


def test_local_video_info_checks_exercise_watch_comment(client, app):
    with app.app_context():
        db.session.add(VideoDataModel(
            id="local-video",
            new_name="local-video.mp4",
            path="D:/media/local-video.mp4",
            original_name="Local video",
        ))
        db.session.commit()

    with patch("app.views.media_api._register_exercise_watch_comment") as register:
        response = client.get("/api/videos/local-video/info")

    assert response.status_code == 200
    register.assert_called_once_with("local-video", "video")


def test_local_audio_info_checks_exercise_watch_comment(client, app):
    with app.app_context():
        db.session.add(MusicDataModel(
            id="local-audio",
            new_name="local-audio.mp3",
            path="D:/media/local-audio.mp3",
            original_name="Local audio",
        ))
        db.session.commit()

    with patch("app.views.media_api._register_exercise_watch_comment") as register:
        response = client.get("/api/musics/local-audio/info")

    assert response.status_code == 200
    register.assert_called_once_with("local-audio", "audio")
