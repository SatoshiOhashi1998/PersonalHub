from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

from app.models import Comment, db
from app.notes.export_comments import export_channel_comments_to_md


CHANNEL_ID = "UC1234567890123456789012"


def test_export_channel_comments_groups_comments_by_video(
    app,
    tmp_path,
    monkeypatch,
):
    export_root = tmp_path / "exports"
    monkeypatch.setenv("EXPORT_DIR", str(export_root))
    monkeypatch.setenv("CHANNEL_EXPORT_DIR", "channels")

    cache_db = MagicMock()
    cache_db.get_channel_details_by_id.return_value = {
        "channel_id": CHANNEL_ID,
        "channel_title": "テストチャンネル",
    }
    cache_db.count_videos.return_value = 2
    cache_db.list_video_details.return_value = [
        {
            "video_id": "video-1",
            "title": "動画タイトル1",
            "published_at": "2026-12-01T10:00:00Z",
        },
        {
            "video_id": "video-2",
            "title": "動画タイトル2",
            "published_at": "2026-12-02T10:00:00Z",
        },
    ]

    monkeypatch.setattr(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        lambda: cache_db,
    )

    with app.app_context():
        db.session.add_all([
            Comment(
                video_id="video-1",
                author="投稿者A",
                media_type="youtube",
                content="動画1のコメント",
                created_at=datetime(2026, 12, 1, 12, 30),
            ),
            Comment(
                video_id="video-2",
                author="投稿者B",
                media_type="youtube",
                content="動画2のコメント",
                created_at=datetime(2026, 12, 2, 13, 45),
            ),
            Comment(
                video_id="video-1",
                author="視聴記録",
                media_type="youtube",
                content="視聴日: 2026-12-01 2回",
                created_at=datetime(2026, 12, 1, 13, 0),
            ),
            Comment(
                video_id="video-1",
                author="別メディア",
                media_type="video",
                content="対象外コメント",
                created_at=datetime(2026, 12, 1, 14, 0),
            ),
        ])
        db.session.commit()

        result = export_channel_comments_to_md(CHANNEL_ID)

    output_path = Path(result["file_path"])
    assert output_path == export_root / "channels" / f"テストチャンネル_{CHANNEL_ID}.md"
    assert output_path.exists()
    assert result["video_count"] == 2
    assert result["comment_count"] == 2

    markdown = output_path.read_text(encoding="utf-8")
    assert "# テストチャンネル" in markdown
    assert "## 動画タイトル1" in markdown
    assert "## 動画タイトル2" in markdown
    assert "動画1のコメント" in markdown
    assert "動画2のコメント" in markdown
    assert "視聴日: 2026-12-01" not in markdown
    assert "視聴記録" not in markdown
    assert "対象外コメント" not in markdown


def test_export_channel_comments_requires_cached_channel(app, tmp_path, monkeypatch):
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))

    cache_db = MagicMock()
    cache_db.get_channel_details_by_id.return_value = None
    monkeypatch.setattr(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        lambda: cache_db,
    )

    with app.app_context():
        try:
            export_channel_comments_to_md(CHANNEL_ID)
        except ValueError as error:
            assert "キャッシュ" in str(error)
        else:
            raise AssertionError("ValueError was not raised")
