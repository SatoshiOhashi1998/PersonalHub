from unittest.mock import patch

import pytest


def assert_error(response, status_code, fragment=None):
    assert response.status_code == status_code
    payload = response.get_json()
    assert isinstance(payload.get("error"), str)
    if fragment:
        assert fragment.lower() in payload["error"].lower()


def test_youtube_download_get_success(client):
    with patch(
        "app.views.youtube_api_view.get_media_directories",
        return_value=["D:/media/videos", "D:/media/music"],
    ):
        response = client.get("/api/youtube/download")

    assert response.status_code == 200
    assert response.get_json()["data"] == ["D:/media/videos", "D:/media/music"]


def test_youtube_download_get_error(client):
    with patch(
        "app.views.youtube_api_view.get_media_directories",
        side_effect=RuntimeError("directory lookup failed"),
    ):
        response = client.get("/api/youtube/download")

    assert_error(response, 500)


def test_youtube_download_missing_video_id(client):
    response = client.post(
        "/api/youtube/download",
        json={"save_dir": "D:/media"},
    )
    assert_error(response, 400)


def test_youtube_download_missing_save_dir(client):
    response = client.post(
        "/api/youtube/download",
        json={"video_id": "abc123"},
    )
    assert_error(response, 400)


def test_youtube_download_success(client):
    with patch(
        "app.views.youtube_api_view.download",
        return_value="D:/media/abc123.mp4",
    ) as download:
        response = client.post(
            "/api/youtube/download",
            json={"video_id": "abc123", "save_dir": "D:/media"},
        )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["data"]["path"] == "D:/media/abc123.mp4"
    assert "message" in payload
    download.assert_called_once()


def test_youtube_download_error(client):
    with patch(
        "app.views.youtube_api_view.download",
        side_effect=RuntimeError("download failed"),
    ):
        response = client.post(
            "/api/youtube/download",
            json={"video_id": "abc123", "save_dir": "D:/media"},
        )

    assert_error(response, 500)


def test_youtube_search_empty_query(client):
    response = client.get("/api/youtube/search")
    assert response.status_code == 200
    assert response.get_json()["data"] == []


def test_youtube_search_empty_query_explicit(client):
    response = client.get("/api/youtube/search?q=")
    assert response.status_code == 200
    assert response.get_json()["data"] == []


def test_youtube_search_success(client):
    expected = [
        {"id": "abc123", "filetitle": "First video", "type": "youtube"},
        {"id": "def456", "filetitle": "Second video", "type": "youtube"},
    ]
    with patch(
        "app.views.youtube_api_view.fetch_youtube_videos",
        return_value=expected,
    ) as fetch:
        response = client.get("/api/youtube/search?q=test")

    assert response.status_code == 200
    items = response.get_json()["data"]
    assert isinstance(items, list)
    assert len(items) == 2
    assert items[0]["id"] == "abc123"
    fetch.assert_called_once_with("test")


def test_youtube_search_error(client):
    with patch(
        "app.views.youtube_api_view.fetch_youtube_videos",
        side_effect=RuntimeError("search failed"),
    ):
        response = client.get("/api/youtube/search?q=test")

    assert_error(response, 500)


def test_youtube_info_success(client):
    expected = {"id": "abc123", "title": "Example video"}
    with patch(
        "app.views.youtube_api_view.fetch_youtube_video_info",
        return_value=expected,
    ):
        response = client.get("/api/youtube/abc123/info")

    assert response.status_code == 200
    assert response.get_json()["data"] == expected


def test_youtube_info_not_found(client):
    with patch(
        "app.views.youtube_api_view.fetch_youtube_video_info",
        return_value=None,
    ):
        response = client.get("/api/youtube/nonexistent/info")

    assert_error(response, 404)


def test_youtube_info_error(client):
    with patch(
        "app.views.youtube_api_view.fetch_youtube_video_info",
        side_effect=RuntimeError("YouTube info error"),
    ):
        response = client.get("/api/youtube/abc123/info")

    assert_error(response, 500)


def test_youtube_cache_video_list_success(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(
        count_videos=lambda **kwargs: 1 if kwargs.get("keyword") else 12,
        count_channels=lambda: 4,
        list_video_details=lambda **kwargs: [{
            "video_id": "abc123",
            "title": "Cached video",
            "channel_title": "Test channel",
        }],
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/videos?page=1&per_page=10&q=cached")

    assert response.status_code == 200
    payload = response.get_json()["data"]
    assert payload["items"][0]["video_id"] == "abc123"
    assert payload["pagination"] == {
        "page": 1,
        "per_page": 10,
        "total": 1,
        "total_pages": 1,
    }
    assert payload["summary"] == {"videos": 12, "channels": 4}
    assert cache_db is not None


def test_youtube_cache_video_list_clamps_pagination(client):
    from types import SimpleNamespace

    captured = {}
    cache_db = SimpleNamespace(
        count_videos=lambda **kwargs: 0,
        count_channels=lambda: 0,
        list_video_details=lambda **kwargs: captured.update(kwargs) or [],
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/videos?page=-2&per_page=500")

    assert response.status_code == 200
    assert captured["limit"] == 100
    assert captured["offset"] == 0


def test_youtube_cache_video_detail_success(client):
    from types import SimpleNamespace

    expected = {"video_id": "abc123", "title": "Cached video"}
    cache_db = SimpleNamespace(
        get_video_details_by_id=lambda video_id: expected if video_id == "abc123" else None,
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/videos/abc123")

    assert response.status_code == 200
    assert response.get_json()["data"] == expected


def test_youtube_cache_video_detail_not_found(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(get_video_details_by_id=lambda video_id: None)
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/videos/missing")

    assert_error(response, 404)


def test_youtube_channel_tags_get(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(get_channel_tags=lambda channel_id: ["勉強", "音楽"])
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/channels/channel1/tags")

    assert response.status_code == 200
    assert response.get_json()["data"] == {
        "channel_id": "channel1",
        "tags": ["勉強", "音楽"],
    }


def test_youtube_channel_tags_insert(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(
        insert_channel_tag=lambda channel_id, tag: ["勉強", tag],
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.post(
            "/api/youtube/cache/channels/channel1/tags",
            json={"tag": "音楽"},
        )

    assert response.status_code == 200
    assert response.get_json()["data"]["tags"] == ["勉強", "音楽"]


def test_youtube_channel_tags_update(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(
        update_channel_tag=lambda channel_id, old_tag, new_tag: ["学習"],
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.put(
            "/api/youtube/cache/channels/channel1/tags",
            json={"old_tag": "勉強", "new_tag": "学習"},
        )

    assert response.status_code == 200
    assert response.get_json()["data"]["tags"] == ["学習"]


def test_youtube_channel_tags_delete(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(
        delete_channel_tag=lambda channel_id, tag: [],
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.delete(
            "/api/youtube/cache/channels/channel1/tags",
            json={"tag": "勉強"},
        )

    assert response.status_code == 200
    assert response.get_json()["data"]["tags"] == []


def test_youtube_channel_tags_validation_error(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(
        insert_channel_tag=lambda channel_id, tag: (_ for _ in ()).throw(ValueError("タグを空にすることはできません。")),
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.post(
            "/api/youtube/cache/channels/channel1/tags",
            json={"tag": " "},
        )

    assert_error(response, 400, "タグ")


def test_youtube_cache_channel_list_includes_all_cached_channels(client):
    from types import SimpleNamespace

    expected = [
        {
            "channel_id": "channel1",
            "channel_title": "Channel",
            "video_count": 0,
            "tags": ["勉強"],
        }
    ]
    cache_db = SimpleNamespace(list_all_channels=lambda: expected)
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/channels")

    assert response.status_code == 200
    assert response.get_json()["data"] == expected

def test_youtube_cache_channel_list_filters_by_exact_tag(client):
    from types import SimpleNamespace

    channels = [
        {"channel_id": "channel1", "channel_title": "VTuber A", "tags": ["VTuber"]},
        {"channel_id": "channel2", "channel_title": "VTuber B", "tags": ["VTuber", "ゲーム"]},
        {"channel_id": "channel3", "channel_title": "Other", "tags": ["VTuber関連"]},
    ]
    cache_db = SimpleNamespace(list_all_channels=lambda: channels)
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/channels?tag=VTuber")

    assert response.status_code == 200
    assert [item["channel_id"] for item in response.get_json()["data"]] == [
        "channel1", "channel2"
    ]


def test_youtube_cache_tag_list_success(client):
    from types import SimpleNamespace

    cache_db = SimpleNamespace(list_tags=lambda: ["お気に入り", "ゲーム"])
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/tags")

    assert response.status_code == 200
    assert response.get_json()["data"] == ["お気に入り", "ゲーム"]


def test_youtube_cache_video_list_filters_by_tag(client):
    from types import SimpleNamespace

    captured = {}
    cache_db = SimpleNamespace(
        list_channel_ids_by_tag=lambda tag: ["channel1", "channel2"],
        count_videos=lambda **kwargs: (captured.setdefault("count", kwargs), 2)[1],
        count_channels=lambda: 2,
        list_video_details=lambda **kwargs: captured.update({"list": kwargs}) or [],
    )
    with patch(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        return_value=cache_db,
    ):
        response = client.get("/api/youtube/cache/videos?tag=お気に入り")

    assert response.status_code == 200
    assert captured["count"]["channel_ids"] == ["channel1", "channel2"]
    assert captured["list"]["channel_ids"] == ["channel1", "channel2"]
    assert response.get_json()["data"]["pagination"]["total"] == 2


def test_youtube_cache_video_list_rejects_blank_tag(client):
    response = client.get("/api/youtube/cache/videos?tag=%20%20")
    assert_error(response, 400, "タグ")


def test_youtube_tag_comment_export_validation(client):
    response = client.post(
        "/api/youtube/comments/export-by-tag",
        json={"tag": " "},
    )
    assert_error(response, 400, "タグ")


def test_youtube_tag_comment_export_success(client):
    expected = {
        "tag": "お気に入り",
        "channel_count": 2,
        "video_count": 5,
        "comment_count": 3,
        "file_path": "D:/exports/comments_tag_お気に入り.md",
    }
    with patch(
        "app.views.youtube_api_view.export_tag_comments_to_md",
        return_value=expected,
    ) as export:
        response = client.post(
            "/api/youtube/comments/export-by-tag",
            json={"tag": " お気に入り "},
        )

    assert response.status_code == 200
    assert response.get_json()["data"] == expected
    export.assert_called_once_with("お気に入り")






def test_youtube_info_uses_local_cache_for_watch_history_video(client):
    from types import SimpleNamespace

    class FakeQuery:
        def filter_by(self, **kwargs):
            assert kwargs == {"video_id": "cached-watch-video", "media_type": "youtube"}
            return self

        def filter(self, condition):
            return self

        def first(self):
            return object()

    fake_comment = SimpleNamespace(
        query=FakeQuery(),
        content=SimpleNamespace(like=lambda pattern: pattern),
    )
    expected = {
        "video_id": "cached-watch-video",
        "title": "Cached watch video",
        "channel_title": "Test channel",
        "thumbnail_high": "https://example.com/thumb.jpg",
    }
    cache_db = SimpleNamespace(
        get_video_details_by_id=lambda video_id: expected
        if video_id == "cached-watch-video"
        else None,
    )

    with (
        patch("app.views.youtube_api_view.Comment", fake_comment),
        patch("myutils.youtube_api.youtube_db.YouTubeDB", return_value=cache_db),
        patch("app.views.youtube_api_view.fetch_youtube_video_info") as fetch_info,
        patch("app.views.youtube_api_view.register_watch_comment"),
    ):
        response = client.get("/api/youtube/cached-watch-video/info")

    assert response.status_code == 200
    assert response.get_json()["data"] == {
        "id": "cached-watch-video",
        "filetitle": "Cached watch video",
        "dirpath": "YouTube / Test channel",
        "thumbnail": "https://example.com/thumb.jpg",
        "type": "youtube",
    }
    fetch_info.assert_not_called()


def test_youtube_info_does_not_fall_back_to_api_when_watch_history_cache_is_missing(client):
    from types import SimpleNamespace

    class FakeQuery:
        def filter_by(self, **kwargs):
            return self

        def filter(self, condition):
            return self

        def first(self):
            return object()

    fake_comment = SimpleNamespace(
        query=FakeQuery(),
        content=SimpleNamespace(like=lambda pattern: pattern),
    )
    cache_db = SimpleNamespace(get_video_details_by_id=lambda video_id: None)

    with (
        patch("app.views.youtube_api_view.Comment", fake_comment),
        patch("myutils.youtube_api.youtube_db.YouTubeDB", return_value=cache_db),
        patch("app.views.youtube_api_view.fetch_youtube_video_info") as fetch_info,
    ):
        response = client.get("/api/youtube/missing-watch-cache/info")

    assert_error(response, 404, "Watch-history video cache not found")
    fetch_info.assert_not_called()
