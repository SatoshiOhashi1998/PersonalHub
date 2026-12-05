from unittest.mock import patch


def test_youtube_cache_search_accepts_multiple_tags_and_keyword_expression(client):
    from types import SimpleNamespace

    expected = {
        "items": [{"video_id": "video1"}],
        "pagination": {"page": 1, "per_page": 45, "total": 1, "total_pages": 1},
        "summary": {"videos": 10, "channels": 3},
    }
    captured = {}

    def search(cache_db, **kwargs):
        captured.update(kwargs)
        return expected

    with (
        patch("myutils.youtube_api.youtube_db.YouTubeDB", return_value=object()),
        patch("app.youtube.cache_search.search_cached_videos", side_effect=search),
    ):
        response = client.get(
            "/api/youtube/cache/search?q=猫+犬+OR+鳥&tag=運動&tag=学習&tag_operator=and"
        )

    assert response.status_code == 200
    assert response.get_json()["data"] == expected
    assert captured["keyword_groups"] == [["猫", "犬"], ["鳥"]]
    assert captured["tags"] == ["運動", "学習"]
    assert captured["tag_operator"] == "and"


def test_youtube_cache_search_rejects_invalid_keyword_expression(client):
    response = client.get("/api/youtube/cache/search?q=猫+OR")
    assert response.status_code == 400
    assert "OR" in response.get_json()["error"]


def test_youtube_cache_search_rejects_invalid_tag_operator(client):
    response = client.get("/api/youtube/cache/search?tag_operator=xor")
    assert response.status_code == 400
