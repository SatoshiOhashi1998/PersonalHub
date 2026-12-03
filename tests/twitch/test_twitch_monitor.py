from app.models import (
    TwitchChannel,
    TwitchMonitorConfig,
    TwitchStreamState,
    db,
)
from app.twitch.monitor import (
    monitor_twitch_streams,
    normalize_twitch_login,
    set_twitch_monitor_enabled,
)


class FakeTwitchClient:
    def __init__(self, streams):
        self.streams = streams

    def get_streams(self, user_ids):
        return self.streams


def _add_channel(user_id="123", login="sample", auto_open=True):
    channel = TwitchChannel(
        twitch_user_id=user_id,
        user_login=login,
        channel_url=f"https://www.twitch.tv/{login}",
        is_monitoring=True,
        auto_open=auto_open,
    )
    db.session.add(channel)
    db.session.commit()
    return channel


def _stream(user_id="123", stream_id="stream-1"):
    return {
        "id": stream_id,
        "user_id": user_id,
        "title": "Live title",
        "game_name": "Just Chatting",
        "started_at": "2026-12-03T08:00:00Z",
        "thumbnail_url": "https://example.com/thumbnail.jpg",
    }


def test_normalize_twitch_login_accepts_login_and_url():
    assert normalize_twitch_login("Example_Channel") == "example_channel"
    assert normalize_twitch_login("https://www.twitch.tv/Example_Channel/") == "example_channel"


def test_normalize_twitch_login_rejects_other_urls():
    import pytest

    with pytest.raises(ValueError):
        normalize_twitch_login("https://example.com/channel")


def test_first_monitor_pass_establishes_baseline_without_opening(client, monkeypatch):
    _add_channel()
    opened = []
    monkeypatch.setattr("app.twitch.monitor.webbrowser.open", lambda *args, **kwargs: opened.append(args[0]) or True)

    result = monitor_twitch_streams(FakeTwitchClient([_stream()]))

    assert result["baseline"] is True
    assert opened == []
    state = db.session.get(TwitchStreamState, "123")
    assert state.is_live is True
    assert state.last_processed_stream_id == "stream-1"
    assert state.last_opened_stream_id is None


def test_new_stream_after_offline_opens_once(client, monkeypatch):
    _add_channel()
    opened = []
    monkeypatch.setattr("app.twitch.monitor.webbrowser.open", lambda *args, **kwargs: opened.append(args[0]) or True)

    monitor_twitch_streams(FakeTwitchClient([_stream("123", "stream-1")]))
    monitor_twitch_streams(FakeTwitchClient([]))
    result = monitor_twitch_streams(FakeTwitchClient([_stream("123", "stream-2")]))
    monitor_twitch_streams(FakeTwitchClient([_stream("123", "stream-2")]))

    assert result["started"] == 1
    assert opened == ["https://www.twitch.tv/sample"]
    state = db.session.get(TwitchStreamState, "123")
    assert state.last_opened_stream_id == "stream-2"


def test_newly_added_live_channel_does_not_open_on_first_observation(client, monkeypatch):
    config = TwitchMonitorConfig(id=1, enabled=True, baseline_pending=False)
    db.session.add(config)
    _add_channel()
    opened = []
    monkeypatch.setattr("app.twitch.monitor.webbrowser.open", lambda *args, **kwargs: opened.append(args[0]) or True)

    monitor_twitch_streams(FakeTwitchClient([_stream()]))

    assert opened == []
    state = db.session.get(TwitchStreamState, "123")
    assert state.last_processed_stream_id == "stream-1"


def test_browser_open_failure_is_retried(client, monkeypatch):
    _add_channel()
    calls = []

    def open_browser(*args, **kwargs):
        calls.append(args[0])
        return len(calls) > 1

    monkeypatch.setattr("app.twitch.monitor.webbrowser.open", open_browser)
    monitor_twitch_streams(FakeTwitchClient([_stream()]))
    monitor_twitch_streams(FakeTwitchClient([]))
    monitor_twitch_streams(FakeTwitchClient([_stream("123", "stream-2")]))
    monitor_twitch_streams(FakeTwitchClient([_stream("123", "stream-2")]))

    assert calls == ["https://www.twitch.tv/sample", "https://www.twitch.tv/sample"]
    state = db.session.get(TwitchStreamState, "123")
    assert state.last_opened_stream_id == "stream-2"


def test_resume_sets_baseline_pending(client):
    set_twitch_monitor_enabled(False)
    config = set_twitch_monitor_enabled(True)
    assert config.enabled is True
    assert config.baseline_pending is True


def test_reenabled_channel_establishes_its_own_baseline(client, monkeypatch):
    db.session.add(TwitchMonitorConfig(id=1, enabled=True, baseline_pending=False))
    db.session.commit()
    channel = _add_channel()
    channel.baseline_pending = True
    state = TwitchStreamState(
        twitch_user_id="123",
        is_live=False,
        stream_id=None,
        last_processed_stream_id="stream-old",
    )
    db.session.add(state)
    db.session.commit()
    opened = []
    monkeypatch.setattr("app.twitch.monitor.webbrowser.open", lambda *args, **kwargs: opened.append(args[0]) or True)

    monitor_twitch_streams(FakeTwitchClient([_stream("123", "stream-current")]))

    assert opened == []
    assert channel.baseline_pending is False
    assert state.last_processed_stream_id == "stream-current"
