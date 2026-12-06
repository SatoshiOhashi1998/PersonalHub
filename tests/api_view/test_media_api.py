import pytest

from app import db
from app.models import MusicDataModel, VideoDataModel


def assert_error(response, status_code, fragment=None):
    assert response.status_code == status_code
    payload = response.get_json()
    assert isinstance(payload.get("error"), str)
    if fragment:
        assert fragment.lower() in payload["error"].lower()


def _create_media(model, *, new_name, path, original_name):
    # The model's string primary key has no default; provide it explicitly.
    item = model(
        id=f"test-{new_name}",
        new_name=new_name,
        path=path,
        original_name=original_name,
    )
    db.session.add(item)
    db.session.commit()
    return item


def test_get_videos_empty(client):
    response = client.get("/api/videos")
    assert response.status_code == 200
    assert isinstance(response.get_json()["data"], list)


def test_get_musics_empty(client):
    response = client.get("/api/musics")
    assert response.status_code == 200
    assert isinstance(response.get_json()["data"], list)


@pytest.mark.parametrize(
    ("endpoint", "model"),
    [
        ("/api/videos", VideoDataModel),
        ("/api/musics", MusicDataModel),
    ],
)
def test_list_media_contains_created_item(client, endpoint, model):
    item = _create_media(
        model,
        new_name="api-test-media",
        path="api-test-media.mp4",
        original_name="original media name",
    )
    response = client.get(endpoint)

    assert response.status_code == 200
    ids = [entry["id"] for entry in response.get_json()["data"]]
    assert item.new_name in ids


def test_get_video_info(client):
    item = _create_media(
        VideoDataModel,
        new_name="video-info",
        path="video-info.mp4",
        original_name="Video Info",
    )
    response = client.get(f"/api/videos/{item.id}/info")

    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload["data"], dict)
    assert payload["data"]["id"] == item.new_name


def test_get_video_info_not_found(client):
    assert_error(client.get("/api/videos/99999999/info"), 404)


def test_get_music_info(client):
    item = _create_media(
        MusicDataModel,
        new_name="music-info",
        path="music-info.mp3",
        original_name="Music Info",
    )
    response = client.get(f"/api/musics/{item.id}/info")

    assert response.status_code == 200
    assert response.get_json()["data"]["id"] == item.new_name


def test_get_music_info_not_found(client):
    assert_error(client.get("/api/musics/99999999/info"), 404)


def test_patch_video_original_name(client):
    item = _create_media(
        VideoDataModel,
        new_name="video-original-name",
        path="123.mp4",
        original_name="before",
    )
    response = client.patch(
        f"/api/videos/{item.id}/original-name",
        json={"original_name": "after"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["data"]["original_name"] == "after"
    db.session.refresh(item)
    assert item.original_name == "after"
    # Renaming the display/original name must not rename the physical media path.
    assert item.path == "123.mp4"


def test_patch_music_original_name(client):
    item = _create_media(
        MusicDataModel,
        new_name="music-original-name",
        path="456.mp3",
        original_name="before",
    )
    response = client.patch(
        f"/api/musics/{item.id}/original-name",
        json={"original_name": "after"},
    )

    assert response.status_code == 200
    assert response.get_json()["data"]["original_name"] == "after"
    db.session.refresh(item)
    assert item.path == "456.mp3"


@pytest.mark.parametrize(
    "body",
    [{}, {"original_name": ""}, {"original_name": "   "}, {"original_name": None}],
)
def test_patch_original_name_invalid_body(client, body):
    response = client.patch("/api/videos/1/original-name", json=body)
    assert response.status_code == 400
    assert "error" in response.get_json()


def test_patch_video_original_name_not_found(client):
    assert_error(
        client.patch(
            "/api/videos/99999999/original-name",
            json={"original_name": "after"},
        ),
        404,
    )


def test_patch_music_original_name_not_found(client):
    assert_error(
        client.patch(
            "/api/musics/99999999/original-name",
            json={"original_name": "after"},
        ),
        404,
    )


def test_reset_media(client):
    response = client.get("/api/reset/media")
    assert response.status_code == 200
    payload = response.get_json()
    assert "message" in payload
    assert "error" not in payload

@pytest.mark.parametrize(
    ("endpoint", "model", "media_name"),
    [
        ("/api/videos", VideoDataModel, "video-thumbnail.mp4"),
        ("/api/musics", MusicDataModel, "audio-thumbnail.mp3"),
    ],
)
def test_media_info_includes_thumbnail_url(
    client, monkeypatch, endpoint, model, media_name
):
    item = _create_media(
        model,
        new_name=media_name,
        path=media_name,
        original_name="Thumbnail media",
    )
    requested_ids = []

    def fake_get_thumbnail(video_id):
        requested_ids.append(video_id)
        return "https://example.com/thumbnail.jpg"

    from app.views import media_api
    monkeypatch.setattr(media_api, "_get_youtube_thumbnail_url", fake_get_thumbnail)

    response = client.get(f"{endpoint}/{item.id}/info")

    assert response.status_code == 200
    assert response.get_json()["data"]["thumbnail_url"] == (
        "https://example.com/thumbnail.jpg"
    )
    assert requested_ids == [item.id]


def test_get_youtube_thumbnail_url_prefers_high_quality(monkeypatch):
    from myutils.youtube_api import youtube_db
    from app.views.media_api import _get_youtube_thumbnail_url

    class FakeYouTubeDB:
        def get_video_details_by_id(self, video_id):
            assert video_id == "cached-video"
            return {
                "thumbnail_default": "https://example.com/default.jpg",
                "thumbnail_medium": "https://example.com/medium.jpg",
                "thumbnail_high": "https://example.com/high.jpg",
            }

    monkeypatch.setattr(youtube_db, "YouTubeDB", FakeYouTubeDB)

    assert _get_youtube_thumbnail_url("cached-video") == (
        "https://example.com/high.jpg"
    )


def test_get_youtube_thumbnail_url_falls_back_to_medium(monkeypatch):
    from myutils.youtube_api import youtube_db
    from app.views.media_api import _get_youtube_thumbnail_url

    class FakeYouTubeDB:
        def get_video_details_by_id(self, video_id):
            return {
                "thumbnail_default": "https://example.com/default.jpg",
                "thumbnail_medium": "https://example.com/medium.jpg",
                "thumbnail_high": None,
            }

    monkeypatch.setattr(youtube_db, "YouTubeDB", FakeYouTubeDB)

    assert _get_youtube_thumbnail_url("cached-video") == (
        "https://example.com/medium.jpg"
    )


def test_get_youtube_thumbnail_url_returns_none_when_cache_misses(monkeypatch):
    from myutils.youtube_api import youtube_db
    from app.views.media_api import _get_youtube_thumbnail_url

    class FakeYouTubeDB:
        def get_video_details_by_id(self, video_id):
            return None

    monkeypatch.setattr(youtube_db, "YouTubeDB", FakeYouTubeDB)

    assert _get_youtube_thumbnail_url("missing-video") is None



@pytest.mark.parametrize(
    ("endpoint", "model", "media_name"),
    [
        ("/api/videos", VideoDataModel, "video-list-thumbnail.mp4"),
        ("/api/musics", MusicDataModel, "audio-list-thumbnail.mp3"),
    ],
)
def test_media_list_includes_thumbnail_url(
    client, monkeypatch, endpoint, model, media_name
):
    item = _create_media(
        model,
        new_name=media_name,
        path=media_name,
        original_name="Thumbnail list media",
    )
    requested_ids = []

    def fake_get_thumbnail_urls(video_ids):
        ids = list(video_ids)
        requested_ids.extend(ids)
        return {video_id: "https://example.com/list-thumbnail.jpg" for video_id in ids}

    from app.views import media_api
    monkeypatch.setattr(
        media_api, "_get_youtube_thumbnail_urls", fake_get_thumbnail_urls
    )

    response = client.get(endpoint)

    assert response.status_code == 200
    entry = next(
        entry for entry in response.get_json()["data"] if entry["id"] == item.new_name
    )
    assert entry["thumbnail_url"] == "https://example.com/list-thumbnail.jpg"
    assert media_name.rsplit(".", 1)[0] in requested_ids


def test_get_youtube_thumbnail_urls_uses_cache_and_quality_fallback(monkeypatch):
    from myutils.youtube_api import youtube_db
    from app.views.media_api import _get_youtube_thumbnail_urls

    class FakeYouTubeDB:
        def get_video_details_by_id(self, video_id):
            records = {
                "high": {
                    "thumbnail_high": "https://example.com/high.jpg",
                    "thumbnail_medium": "https://example.com/medium.jpg",
                },
                "medium": {
                    "thumbnail_high": None,
                    "thumbnail_medium": "https://example.com/medium.jpg",
                    "thumbnail_default": "https://example.com/default.jpg",
                },
                "missing": None,
            }
            return records[video_id]

    monkeypatch.setattr(youtube_db, "YouTubeDB", FakeYouTubeDB)

    assert _get_youtube_thumbnail_urls(["high", "medium", "missing"]) == {
        "high": "https://example.com/high.jpg",
        "medium": "https://example.com/medium.jpg",
        "missing": None,
    }


def test_local_thumbnail_lookup_uses_extension_priority(tmp_path, monkeypatch):
    from app.views.media_api import _get_local_thumbnail_filename

    for name in ("sample.png", "sample.webp", "sample.jpeg", "sample.jpg"):
        (tmp_path / name).write_bytes(b"image")
    monkeypatch.setenv("THUMBNAIL_DIR", str(tmp_path))

    assert _get_local_thumbnail_filename("sample") == "sample.jpg"


def test_local_thumbnail_lookup_returns_none_when_directory_is_missing(monkeypatch, tmp_path):
    from app.views.media_api import _get_local_thumbnail_filename

    monkeypatch.setenv("THUMBNAIL_DIR", str(tmp_path / "missing"))
    assert _get_local_thumbnail_filename("sample") is None


def test_media_thumbnail_url_falls_back_to_local_file(tmp_path, monkeypatch):
    from app.views import media_api

    (tmp_path / "local-id.png").write_bytes(b"image")
    monkeypatch.setenv("THUMBNAIL_DIR", str(tmp_path))
    monkeypatch.setattr(media_api, "_get_youtube_thumbnail_url", lambda _video_id: None)

    assert media_api._get_media_thumbnail_url("local-id") == (
        "/api/media/thumbnails/local-id.png"
    )


def test_media_thumbnail_url_prefers_youtube_cache(tmp_path, monkeypatch):
    from app.views import media_api

    (tmp_path / "cached-id.jpg").write_bytes(b"image")
    monkeypatch.setenv("THUMBNAIL_DIR", str(tmp_path))
    monkeypatch.setattr(
        media_api,
        "_get_youtube_thumbnail_url",
        lambda _video_id: "https://example.com/youtube.jpg",
    )

    assert media_api._get_media_thumbnail_url("cached-id") == (
        "https://example.com/youtube.jpg"
    )


def test_serve_local_thumbnail(client, tmp_path, monkeypatch):
    image_path = tmp_path / "served.png"
    image_path.write_bytes(b"image-data")
    monkeypatch.setenv("THUMBNAIL_DIR", str(tmp_path))

    response = client.get("/api/media/thumbnails/served.png")

    assert response.status_code == 200
    assert response.data == b"image-data"


def test_serve_local_thumbnail_rejects_path_traversal(client, tmp_path, monkeypatch):
    monkeypatch.setenv("THUMBNAIL_DIR", str(tmp_path))

    response = client.get("/api/media/thumbnails/../secret.jpg")

    assert response.status_code == 404


def test_media_search_matches_title_channel_and_partial_tag_but_returns_local_items(
    client, monkeypatch
):
    from myutils.youtube_api import youtube_db
    from app.views import media_api

    channel_videos = [
        {"video_id": "channel-video", "channel_id": "channel-1"},
        {"video_id": "tag-audio", "channel_id": "channel-2"},
        {"video_id": "cache-only-video", "channel_id": "channel-1"},
    ]

    class FakeYouTubeDB:
        def list_all_channels(self):
            return [
                {
                    "channel_id": "channel-1",
                    "channel_title": "Needle Channel",
                    "tags": ["general"],
                },
                {
                    "channel_id": "channel-2",
                    "channel_title": "Another Channel",
                    "tags": ["NeedleTag"],
                },
                {
                    "channel_id": "channel-3",
                    "channel_title": "Unrelated",
                    "tags": ["other"],
                },
            ]

        def count_videos(self, **kwargs):
            return len([
                item for item in channel_videos
                if item["channel_id"] in kwargs.get("channel_ids", [])
            ])

        def list_video_details(self, **kwargs):
            return [
                item for item in channel_videos
                if item["channel_id"] in kwargs.get("channel_ids", [])
            ]

    monkeypatch.setattr(youtube_db, "YouTubeDB", FakeYouTubeDB)
    monkeypatch.setattr(
        media_api,
        "_get_media_thumbnail_urls",
        lambda ids: {item_id: None for item_id in ids},
    )

    db.session.add(VideoDataModel(
        id="channel-video",
        new_name="channel-video.mp4",
        path="channel-video.mp4",
        original_name="Needle in the title",
    ))
    db.session.add(MusicDataModel(
        id="tag-audio",
        new_name="tag-audio.mp3",
        path="tag-audio.mp3",
        original_name="Audio from tagged channel",
    ))
    db.session.commit()
    _create_media(
        VideoDataModel,
        new_name="title-only.mp4",
        path="title-only.mp4",
        original_name="A separate Needle title",
    )

    # Cache-only video is deliberately not registered in the local media DB.
    response = client.get("/api/media/search?q=Needle")

    assert response.status_code == 200
    results = response.get_json()["data"]
    result_ids = {item["id"] for item in results}
    assert result_ids == {"channel-video", "tag-audio", "title-only"}
    assert len(results) == 3
    assert {item["type"] for item in results} == {"video", "audio"}


def test_media_search_can_filter_by_media_type(client, monkeypatch):
    from myutils.youtube_api import youtube_db
    from app.views import media_api

    class FakeYouTubeDB:
        def list_all_channels(self):
            return []

    monkeypatch.setattr(youtube_db, "YouTubeDB", FakeYouTubeDB)
    monkeypatch.setattr(
        media_api,
        "_get_media_thumbnail_urls",
        lambda ids: {item_id: None for item_id in ids},
    )

    _create_media(
        VideoDataModel,
        new_name="typed-video.mp4",
        path="typed-video.mp4",
        original_name="Searchable title",
    )
    _create_media(
        MusicDataModel,
        new_name="typed-audio.mp3",
        path="typed-audio.mp3",
        original_name="Searchable title",
    )

    response = client.get("/api/media/search?q=Searchable&type=audio")

    assert response.status_code == 200
    assert [item["type"] for item in response.get_json()["data"]] == ["audio"]
