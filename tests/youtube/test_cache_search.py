import pytest

from app.youtube.cache_search import parse_keyword_groups, search_cached_videos
from myutils.youtube_api.youtube_db import YouTubeDB


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("猫 犬", [["猫", "犬"]]),
        ("猫 OR 犬", [["猫"], ["犬"]]),
        ("猫 犬 OR 鳥", [["猫", "犬"], ["鳥"]]),
        ("猫 OR 犬 鳥", [["猫"], ["犬", "鳥"]]),
        ('"猫 OR 犬" 鳥', [["猫 OR 犬", "鳥"]]),
        ("", []),
    ],
)
def test_parse_keyword_groups(query, expected):
    assert parse_keyword_groups(query) == expected


@pytest.mark.parametrize("query", ["OR 猫", "猫 OR", "猫 OR OR 犬"])
def test_parse_keyword_groups_rejects_invalid_or_expression(query):
    with pytest.raises(ValueError):
        parse_keyword_groups(query)


def create_cache(tmp_path):
    db = YouTubeDB(tmp_path / "youtube.db")
    db.insert_channel("channel-a", "Alpha")
    db.insert_channel("channel-b", "Beta")
    db.insert_channel("channel-c", "Gamma")
    db.update_channel_tags("channel-a", ["運動", "学習"])
    db.update_channel_tags("channel-b", ["運動"])
    db.update_channel_tags("channel-c", ["学習"])

    for video_id, title, channel_id in (
        ("a1", "猫 犬の動画", "channel-a"),
        ("a2", "猫だけ", "channel-a"),
        ("b1", "犬の動画", "channel-b"),
        ("c1", "鳥の動画", "channel-c"),
    ):
        db.insert_video({
            "video_id": video_id,
            "title": title,
            "channel_id": channel_id,
            "published_at": "2026-12-01T00:00:00Z",
        })
    return db


def test_search_cached_videos_combines_keyword_groups_with_or(tmp_path):
    db = create_cache(tmp_path)

    result = search_cached_videos(
        db,
        keyword_groups=[["猫", "犬"], ["鳥"]],
        per_page=20,
    )

    assert {item["video_id"] for item in result["items"]} == {"a1", "c1"}
    assert result["pagination"]["total"] == 2


def test_search_cached_videos_uses_and_for_terms_inside_group(tmp_path):
    db = create_cache(tmp_path)

    result = search_cached_videos(
        db,
        keyword_groups=[["猫", "犬"]],
        per_page=20,
    )

    assert [item["video_id"] for item in result["items"]] == ["a1"]


def test_search_cached_videos_tag_or_is_default(tmp_path):
    db = create_cache(tmp_path)

    result = search_cached_videos(
        db,
        tags=["運動", "学習"],
        per_page=20,
    )

    assert {item["video_id"] for item in result["items"]} == {"a1", "a2", "b1", "c1"}


def test_search_cached_videos_tag_and_requires_all_tags(tmp_path):
    db = create_cache(tmp_path)

    result = search_cached_videos(
        db,
        tags=["運動", "学習"],
        tag_operator="and",
        per_page=20,
    )

    assert {item["video_id"] for item in result["items"]} == {"a1", "a2"}


def test_search_cached_videos_preserves_pagination(tmp_path):
    db = create_cache(tmp_path)

    result = search_cached_videos(db, page=2, per_page=2)

    assert result["pagination"] == {
        "page": 2,
        "per_page": 2,
        "total": 4,
        "total_pages": 2,
    }
    assert len(result["items"]) == 2
