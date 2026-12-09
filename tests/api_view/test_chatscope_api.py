import sqlite3


def _create_chat_db(path):
    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                comment TEXT NOT NULL,
                author_name TEXT NOT NULL,
                title TEXT NOT NULL,
                channel TEXT NOT NULL,
                url TEXT NOT NULL,
                date TEXT
            )
        """)
        conn.executemany("""
            INSERT INTO comments(
                video_id, timestamp, comment, author_name, title,
                channel, url, date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            ("video1", "00:00:01", "hello world", "user1", "Title One", "Channel A", "https://youtube.com/watch?v=video1", "2026-12-01"),
            ("video1", "00:00:02", "hello again", "user2", "Title One", "Channel A", "https://youtube.com/watch?v=video1", "2026-12-01"),
            ("video2", "00:00:03", "other text", "user3", "Title Two", "Channel B", "https://youtube.com/watch?v=video2", "2026-12-02"),
        ])


def test_chatscope_search_groups_comments_and_counts(client, tmp_path, monkeypatch):
    db_path = tmp_path / "comments.db"
    _create_chat_db(db_path)
    monkeypatch.setenv("COMMENTS_DB_PATH", str(db_path))

    response = client.get("/api/chatscope/search?period=all&q=hello")
    assert response.status_code == 200
    payload = response.get_json()["data"]
    assert payload["pagination"]["total"] == 1
    assert payload["items"][0]["video_id"] == "video1"
    assert payload["items"][0]["matched_count"] == 2


def test_chatscope_search_filters_channel_and_sort(client, tmp_path, monkeypatch):
    db_path = tmp_path / "comments.db"
    _create_chat_db(db_path)
    monkeypatch.setenv("COMMENTS_DB_PATH", str(db_path))

    response = client.get("/api/chatscope/search?period=all&channel=Channel%20B")
    assert response.status_code == 200
    assert response.get_json()["data"]["items"][0]["video_id"] == "video2"


def test_chatscope_video_comments_returns_matching_rows(client, tmp_path, monkeypatch):
    db_path = tmp_path / "comments.db"
    _create_chat_db(db_path)
    monkeypatch.setenv("COMMENTS_DB_PATH", str(db_path))

    response = client.get("/api/chatscope/videos/video1/comments?period=all&q=hello")
    assert response.status_code == 200
    payload = response.get_json()["data"]
    assert payload["video"]["title"] == "Title One"
    assert [item["timestamp"] for item in payload["items"]] == ["00:00:01", "00:00:02"]
