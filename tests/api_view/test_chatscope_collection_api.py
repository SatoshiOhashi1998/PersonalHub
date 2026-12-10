import app.views.chatscope_collection_api as collection_api
from myutils.youtube_api.youtube_db import YouTubeDB


class FakeProcess:
    def __init__(self, return_code=None):
        self.return_code = return_code

    def poll(self):
        return self.return_code


def _prepare_collector(tmp_path, monkeypatch):
    collector_dir = tmp_path / "youtube-live-chat-collector"
    collector_dir.mkdir()
    (collector_dir / "main.py").write_text("print('collector')", encoding="utf-8")
    monkeypatch.setenv("YOUTUBE_LIVE_CHAT_COLLECTOR_DIR", str(collector_dir))
    youtube_db = tmp_path / "youtube.db"
    youtube_db.touch()
    monkeypatch.setenv("YOUTUBE_DB_PATH", str(youtube_db))
    monkeypatch.setattr(collection_api, "_collection_job", None)
    return collector_dir


def test_start_current_collection_and_reject_duplicate(client, tmp_path, monkeypatch):
    collector_dir = _prepare_collector(tmp_path, monkeypatch)
    calls = []
    process = FakeProcess()

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return process

    monkeypatch.setattr(collection_api.subprocess, "Popen", fake_popen)

    response = client.post(
        "/api/chatscope/collection/start",
        json={"command": "current"},
    )

    assert response.status_code == 202
    assert response.get_json()["data"]["status"] == "running"
    assert calls[0][0][1:3] == ["main.py", "current"]
    assert calls[0][1]["cwd"] == str(collector_dir)
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["env"]["YOUTUBE_DB_PATH"] == str(tmp_path / "youtube.db")
    assert calls[0][1]["env"]["PYTHONIOENCODING"] == "utf-8"
    assert calls[0][1]["env"]["PYTHONUTF8"] == "1"

    duplicate = client.post(
        "/api/chatscope/collection/start",
        json={"command": "historical"},
    )
    assert duplicate.status_code == 409


def test_start_historical_collection_with_date_range(client, tmp_path, monkeypatch):
    _prepare_collector(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(
        YouTubeDB,
        "list_all_channels",
        lambda self: [{"channel_id": "UC1234567890123456789012"}],
    )

    monkeypatch.setattr(
        collection_api.subprocess,
        "Popen",
        lambda args, **kwargs: calls.append(args) or FakeProcess(),
    )

    response = client.post(
        "/api/chatscope/collection/start",
        json={
            "command": "historical",
            "channel_id": "UC1234567890123456789012",
            "start_date": "2025-01-01",
            "end_date": "2025-02-01",
        },
    )

    assert response.status_code == 202
    assert response.get_json()["data"]["channel_id"] == "UC1234567890123456789012"
    assert calls[0][-6:] == [
        "--channel-id", "UC1234567890123456789012",
        "--start-date", "2025-01-01",
        "--end-date", "2025-02-01",
    ]
    assert calls[0][1:3] == ["main.py", "historical"]


def test_collection_rejects_invalid_command_and_dates(client, tmp_path, monkeypatch):
    _prepare_collector(tmp_path, monkeypatch)
    monkeypatch.setattr(
        YouTubeDB,
        "list_all_channels",
        lambda self: [{"channel_id": "UC1234567890123456789012"}],
    )

    invalid_command = client.post(
        "/api/chatscope/collection/start",
        json={"command": "interactive"},
    )
    assert invalid_command.status_code == 400

    invalid_dates = client.post(
        "/api/chatscope/collection/start",
        json={
            "command": "historical",
            "channel_id": "UC1234567890123456789012",
            "start_date": "2025-02-01",
            "end_date": "2025-01-01",
        },
    )
    assert invalid_dates.status_code == 400

 
def test_historical_requires_registered_channel_id(client, tmp_path, monkeypatch):
    _prepare_collector(tmp_path, monkeypatch)

    missing = client.post(
        "/api/chatscope/collection/start",
        json={"command": "historical"},
    )
    assert missing.status_code == 400

    unknown = client.post(
        "/api/chatscope/collection/start",
        json={"command": "historical", "channel_id": "UC0000000000000000000000"},
    )
    assert unknown.status_code == 400
