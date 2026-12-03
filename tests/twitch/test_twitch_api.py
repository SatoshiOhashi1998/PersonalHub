from app.models import TwitchChannel, TwitchMonitorConfig, db


def test_get_twitch_channels_empty(client):
    response = client.get("/api/twitch/channels")
    assert response.status_code == 200
    assert response.get_json()["data"] == []


def test_post_twitch_channel_requires_json(client):
    response = client.post("/api/twitch/channels")
    assert response.status_code == 400
    assert "error" in response.get_json()


def test_get_monitor_status_creates_default_config(client):
    response = client.get("/api/twitch/monitor/status")
    assert response.status_code == 200
    assert response.get_json()["data"] == {
        "enabled": True,
        "interval_seconds": 300,
        "baseline_pending": True,
        "channels": 0,
    }
    assert db.session.get(TwitchMonitorConfig, 1) is not None


def test_stop_and_resume_monitor(client):
    stopped = client.post("/api/twitch/monitor/stop")
    assert stopped.status_code == 200
    assert stopped.get_json()["data"]["enabled"] is False

    resumed = client.post("/api/twitch/monitor/start")
    assert resumed.status_code == 200
    assert resumed.get_json()["data"]["enabled"] is True
    assert resumed.get_json()["data"]["baseline_pending"] is True


def test_delete_twitch_channel_removes_state(client):
    channel = TwitchChannel(
        twitch_user_id="123",
        user_login="sample",
        channel_url="https://www.twitch.tv/sample",
    )
    db.session.add(channel)
    db.session.commit()
    from app.models import TwitchStreamState
    state = TwitchStreamState(twitch_user_id="123", is_live=True, stream_id="stream-1")
    db.session.add(state)
    db.session.commit()

    response = client.delete("/api/twitch/channels/123")

    assert response.status_code == 200
    assert db.session.get(TwitchChannel, "123") is None
    assert db.session.get(TwitchStreamState, "123") is None
