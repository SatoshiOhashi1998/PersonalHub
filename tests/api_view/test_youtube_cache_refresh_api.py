from unittest.mock import patch

from types import SimpleNamespace


CHANNEL_ID = "UC1234567890123456789012"


def assert_error(response, status_code, fragment=None):
    assert response.status_code == status_code
    message = response.get_json()["error"]
    if fragment:
        assert fragment in message


def test_youtube_cache_refresh_rejects_invalid_channel_id(client):
    with patch("myutils.youtube_api.create_youtube_api") as create_api:
        response = client.post(
            "/api/youtube/cache/refresh",
            json={
                "channel_id": "invalid",
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
            },
        )

    assert_error(response, 400, "チャンネルID")
    create_api.assert_not_called()


def test_youtube_cache_refresh_rejects_invalid_date_range(client):
    with patch("myutils.youtube_api.create_youtube_api") as create_api:
        response = client.post(
            "/api/youtube/cache/refresh",
            json={
                "channel_id": CHANNEL_ID,
                "start_date": "2026-12-01",
                "end_date": "2026-11-30",
            },
        )

    assert_error(response, 400, "開始日")
    create_api.assert_not_called()


def test_youtube_cache_refresh_success(client):
    expected = {
        "channel_id": CHANNEL_ID,
        "channel_title": "Test Channel",
        "start_date": "2026-11-01",
        "end_date": "2026-11-30",
        "fetched_count": 12,
        "inserted_count": 3,
        "updated_count": 9,
    }
    api = SimpleNamespace(
        refresh_channel_videos_by_date=lambda **kwargs: expected
    )
    with patch("myutils.youtube_api.create_youtube_api", return_value=api):
        response = client.post(
            "/api/youtube/cache/refresh",
            json={
                "channel_id": CHANNEL_ID,
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
            },
        )

    assert response.status_code == 200
    assert response.get_json()["data"] == expected


def test_youtube_cache_refresh_maps_validation_error_to_bad_request(client):
    api = SimpleNamespace(
        refresh_channel_videos_by_date=lambda **kwargs: (_ for _ in ()).throw(
            ValueError("channel not found")
        )
    )
    with patch("myutils.youtube_api.create_youtube_api", return_value=api):
        response = client.post(
            "/api/youtube/cache/refresh",
            json={
                "channel_id": CHANNEL_ID,
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
            },
        )

    assert_error(response, 400, "channel not found")


def test_youtube_cache_refresh_rejects_non_object_json(client):
    response = client.post(
        "/api/youtube/cache/refresh",
        json=["not", "an", "object"],
    )

    assert_error(response, 400, "JSON")
