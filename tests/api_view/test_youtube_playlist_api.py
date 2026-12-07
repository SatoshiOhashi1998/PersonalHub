from unittest.mock import patch


def test_youtube_oauth_start_redirects_to_google(client):
    with patch(
        "app.views.youtube_playlist_api.build_authorization_url",
        return_value="https://accounts.google.com/o/oauth2/v2/auth?state=test",
    ):
        response = client.get("/api/youtube/oauth/start?next=/react/MediaPlayer/watch?v=abc&type=youtube")

    assert response.status_code == 302
    assert response.headers["Location"].startswith("https://accounts.google.com/")


def test_youtube_oauth_status(client):
    with patch("app.views.youtube_playlist_api.is_connected", return_value=True):
        response = client.get("/api/youtube/oauth/status")

    assert response.status_code == 200
    assert response.get_json()["data"] == {"connected": True}


def test_youtube_oauth_callback_success(client):
    with patch(
        "app.views.youtube_playlist_api.complete_authorization",
        return_value="/react/MediaPlayer/watch?v=abc&type=youtube",
    ) as complete:
        response = client.get("/api/youtube/oauth/callback?code=auth-code&state=valid-state")

    assert response.status_code == 302
    assert response.headers["Location"].endswith(
        "/react/MediaPlayer/watch?v=abc&type=youtube&youtube_oauth=connected"
    )
    complete.assert_called_once_with("auth-code", "valid-state")


def test_youtube_oauth_callback_rejects_missing_parameters(client):
    response = client.get("/api/youtube/oauth/callback?code=auth-code")

    assert response.status_code == 302
    assert "youtube_oauth=error" in response.headers["Location"]


def test_youtube_playlists_success(client):
    expected = [{"id": "PL123", "title": "Favorites", "item_count": 4}]
    with patch("app.views.youtube_playlist_api.list_playlists", return_value=expected):
        response = client.get("/api/youtube/playlists")

    assert response.status_code == 200
    assert response.get_json()["data"] == expected


def test_youtube_playlist_insert_success(client):
    expected = {"id": "item123", "playlist_id": "PL123", "video_id": "video123"}
    with patch(
        "app.views.youtube_playlist_api.add_video_to_playlist",
        return_value=expected,
    ) as add_video:
        response = client.post(
            "/api/youtube/playlists/PL123/videos",
            json={"video_id": "video123"},
        )

    assert response.status_code == 200
    assert response.get_json()["data"] == expected
    add_video.assert_called_once_with("PL123", "video123")


def test_youtube_playlist_insert_requires_video_id(client):
    response = client.post(
        "/api/youtube/playlists/PL123/videos",
        json={},
    )

    assert response.status_code == 400
