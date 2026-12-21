import pytest

from app.models import (
    YoutubeChannel,
    YoutubeMonitorConfig,
    YoutubeStreamState,
    db,
)
from app.youtube.monitor import (
    monitor_youtube_streams,
    normalize_youtube_channel_url,
    register_youtube_channel,
    set_youtube_monitor_enabled,
)


CHANNEL_ID = "UC" + "a" * 22


class FakeExtractor:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def __call__(self, url, *, flat=False):
        self.calls.append((url, flat))
        if self.error:
            raise self.error
        return self.result


def _add_channel(auto_open=True):
    channel = YoutubeChannel(
        channel_id=CHANNEL_ID,
        channel_name="Sample Channel",
        channel_url=f"https://www.youtube.com/channel/{CHANNEL_ID}",
        is_monitoring=True,
        auto_open=auto_open,
        baseline_pending=True,
    )
    db.session.add(channel)
    db.session.commit()
    return channel


def _live(stream_id="video-1"):
    return {
        "id": stream_id,
        "title": "Live title",
        "live_status": "is_live",
        "webpage_url": f"https://www.youtube.com/watch?v={stream_id}",
        "thumbnail": "https://example.com/thumb.jpg",
    }


def test_normalize_youtube_channel_url_accepts_handle_and_channel_id():
    assert normalize_youtube_channel_url("https://www.youtube.com/@sample/") == (
        "https://www.youtube.com/@sample"
    )
    assert normalize_youtube_channel_url(CHANNEL_ID).endswith(CHANNEL_ID)


def test_normalize_youtube_channel_url_rejects_video_url():
    with pytest.raises(ValueError):
        normalize_youtube_channel_url("https://www.youtube.com/watch?v=abc")


def test_register_youtube_channel_resolves_handle(client):
    extractor = FakeExtractor({
        "id": CHANNEL_ID,
        "channel_id": CHANNEL_ID,
        "channel": "Sample Channel",
    })

    channel = register_youtube_channel(
        "https://www.youtube.com/@sample",
        extractor=extractor,
    )

    assert channel.channel_id == CHANNEL_ID
    assert channel.channel_name == "Sample Channel"
    assert channel.baseline_pending is True
    assert extractor.calls == [("https://www.youtube.com/@sample", True)]


def test_first_live_observation_is_baseline_and_does_not_open(client, monkeypatch):
    _add_channel()
    opened = []
    monkeypatch.setattr(
        "app.youtube.monitor.webbrowser.open",
        lambda *args, **kwargs: opened.append(args[0]) or True,
    )

    result = monitor_youtube_streams(extractor=FakeExtractor(_live()))

    assert result["checked"] == 1
    assert result["started"] == 0
    assert opened == []
    state = db.session.get(YoutubeStreamState, CHANNEL_ID)
    assert state.is_live is True
    assert state.last_processed_stream_id == "video-1"


def test_offline_to_live_opens_once(client, monkeypatch):
    channel = _add_channel()
    channel.baseline_pending = False
    config = YoutubeMonitorConfig(id=1, enabled=True, baseline_pending=False)
    db.session.add(config)
    db.session.commit()
    opened = []
    monkeypatch.setattr(
        "app.youtube.monitor.webbrowser.open",
        lambda *args, **kwargs: opened.append(args[0]) or True,
    )

    monitor_youtube_streams(extractor=FakeExtractor(None))
    result = monitor_youtube_streams(extractor=FakeExtractor(_live("video-2")))
    monitor_youtube_streams(extractor=FakeExtractor(_live("video-2")))

    assert result["started"] == 1
    assert opened == ["http://localhost:5000/react/MediaPlayer/watch?v=video-2&type=youtube"]
    state = db.session.get(YoutubeStreamState, CHANNEL_ID)
    assert state.last_opened_stream_id == "video-2"


def test_extraction_error_preserves_previous_live_state(client):
    channel = _add_channel()
    channel.baseline_pending = False
    state = YoutubeStreamState(
        channel_id=CHANNEL_ID,
        is_live=True,
        stream_id="existing-video",
        title="Existing title",
        stream_url="https://www.youtube.com/watch?v=existing-video",
    )
    db.session.add(state)
    db.session.commit()

    result = monitor_youtube_streams(
        extractor=FakeExtractor(error=RuntimeError("temporary network error"))
    )

    assert result["errors"] == 1
    assert state.is_live is True
    assert state.stream_id == "existing-video"
    assert channel.last_error == "temporary network error"


def test_resume_marks_channels_for_baseline(client):
    channel = _add_channel()
    channel.baseline_pending = False
    db.session.add(YoutubeMonitorConfig(id=1, enabled=True, baseline_pending=False))
    db.session.commit()

    set_youtube_monitor_enabled(False)
    config = set_youtube_monitor_enabled(True)

    assert config.enabled is True
    assert config.baseline_pending is True
    assert channel.baseline_pending is True

def test_browser_open_failure_is_retried(client, monkeypatch):
    _add_channel()
    calls = []

    def open_browser(url, **kwargs):
        calls.append(url)
        return len(calls) > 1

    monkeypatch.setattr("app.youtube.monitor.webbrowser.open", open_browser)
    monitor_youtube_streams(extractor=FakeExtractor(_live("video-1")))
    monitor_youtube_streams(extractor=FakeExtractor(None))
    monitor_youtube_streams(extractor=FakeExtractor(_live("video-2")))
    monitor_youtube_streams(extractor=FakeExtractor(_live("video-2")))

    assert calls == [
        "http://localhost:5000/react/MediaPlayer/watch?v=video-2&type=youtube",
        "http://localhost:5000/react/MediaPlayer/watch?v=video-2&type=youtube",
    ]
    state = db.session.get(YoutubeStreamState, CHANNEL_ID)
    assert state.last_opened_stream_id == "video-2"

def test_yt_dlp_not_live_result_is_treated_as_offline(client):
    from yt_dlp.utils import DownloadError

    _add_channel()
    result = monitor_youtube_streams(
        extractor=FakeExtractor(error=DownloadError("The channel is not currently live"))
    )

    assert result["checked"] == 1
    assert result["errors"] == 0
    state = db.session.get(YoutubeStreamState, CHANNEL_ID)
    assert state.is_live is False

 
@pytest.mark.parametrize(
    "message",
    [
        "This live event will begin in 281 days.",
        "This live event will begin in 27 hours.",
        "This live event will begin in a few moments.",
        "The channel is not currently live",
    ],
)
def test_expected_upcoming_and_offline_errors_are_not_monitor_failures(client, message):
    from yt_dlp.utils import DownloadError

    _add_channel()
    result = monitor_youtube_streams(
        extractor=FakeExtractor(error=DownloadError(message))
    )

    assert result["checked"] == 1
    assert result["errors"] == 0
    channel = db.session.get(YoutubeChannel, CHANNEL_ID)
    assert channel.last_error is None
    state = db.session.get(YoutubeStreamState, CHANNEL_ID)
    assert state.is_live is False


def test_yt_dlp_logger_suppresses_expected_upcoming_errors(caplog):
    from app.youtube.monitor import _YtDlpLogger

    ydl_logger = _YtDlpLogger()
    with caplog.at_level("ERROR"):
        ydl_logger.error("ERROR: [youtube] abc: This live event will begin in 496 days.")
        ydl_logger.error("ERROR: [youtube:tab] UCabc: The channel is not currently live")

    assert caplog.records == []


def test_yt_dlp_logger_keeps_unexpected_errors(caplog):
    from app.youtube.monitor import _YtDlpLogger

    ydl_logger = _YtDlpLogger()
    with caplog.at_level("ERROR"):
        ydl_logger.error("ERROR: [youtube] temporary network failure")

    assert "temporary network failure" in caplog.text
