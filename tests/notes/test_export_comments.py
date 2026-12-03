import unicodedata
from datetime import datetime
from pathlib import Path

from app.models import db, Comment, VideoDataModel
from app.notes.export_comments import (
    export_today_comments_to_md,
    export_tag_comments_to_md,
    get_export_directory,
)


class TestExportTodayCommentsToMd:
    def test_export_no_comments(self, app, tmp_path):
        """本日のコメントがない場合でもMarkdownファイルを作成する。"""
        with app.app_context():
            result = export_today_comments_to_md(
                output_dir=tmp_path,
                now=datetime(2026, 9, 18, 23, 0, 0),
            )

            assert result is not None

            file_path = Path(result)

            assert file_path.exists()
            assert file_path.name == "comments_2026-09-18.md"

            content = file_path.read_text(encoding="utf-8")

            assert "# 本日のコメントまとめ (2026-09-18)" in content
            assert "合計コメント数: **0件**" in content

    def test_export_multiline_comment(self, app, tmp_path):
        """複数行・空行を含むコメントが正しく引用ブロックになる。"""
        with app.app_context():
            comment = Comment(
                video_id="test-video",
                media_type="video",
                content="1行目\n2行目\n\n4行目",
                created_at=datetime(2026, 9, 8, 12, 0, 0),
            )
            db.session.add(comment)
            db.session.commit()

            video = VideoDataModel(
                id="test-video",
                new_name="test-video.mp4",
                path=str(tmp_path / "test-video.mp4"),
                original_name="テスト動画",
            )
            db.session.add(video)
            db.session.commit()

            result = export_today_comments_to_md(
                output_dir=tmp_path,
                now=datetime(2026, 9, 8, 23, 0, 0),
            )

            assert result is not None

            content = Path(result).read_text(encoding="utf-8")

            assert "> 1行目" in content
            assert "> 2行目" in content
            assert "> " in content
            assert "> 4行目" in content

    def test_heading_is_normalized_to_nfc(self, app, tmp_path):
        """見出しがUnicode NFC形式に正規化される。"""
        with app.app_context():
            # NFD形式の文字列を作る
            media_name = unicodedata.normalize(
                "NFD",
                "なぜ日本語なのか"
            )

            comment = Comment(
                video_id="test-video",
                media_type="video",
                content="テストコメント",
                created_at=datetime(2026, 9, 8, 12, 0, 0),
            )
            db.session.add(comment)
            db.session.commit()

            video = VideoDataModel(
                id="test-video",
                new_name="test-video.mp4",
                path=str(tmp_path / "test-video.mp4"),
                original_name=media_name,
            )
            db.session.add(video)
            db.session.commit()

            result = export_today_comments_to_md(
                output_dir=tmp_path,
                now=datetime(2026, 9, 8, 23, 0, 0),
            )

            content = Path(result).read_text(encoding="utf-8")

            # セクション見出し（##）ではなくメディア名の見出し（###）を取得
            heading = next(
                line
                for line in content.splitlines()
                if line.startswith("### ")
            )

            heading_text = heading[4:]

            assert heading_text == unicodedata.normalize(
                "NFC",
                media_name
            )

            assert unicodedata.is_normalized(
                "NFC",
                heading_text
            )

    def test_existing_file_is_overwritten(self, app, tmp_path):
        """既存のMarkdownファイルが完全に上書きされる。"""
        with app.app_context():
            old_file = (
                tmp_path /
                "comments_2026-09-08.md"
            )

            old_file.write_text(
                "古い内容\n削除されるべき内容",
                encoding="utf-8"
            )

            comment = Comment(
                video_id="test-video",
                media_type="video",
                content="新しいコメント",
                created_at=datetime(2026, 9, 8, 12, 0, 0),
            )
            db.session.add(comment)
            db.session.commit()

            video = VideoDataModel(
                id="test-video",
                new_name="test-video.mp4",
                path=str(tmp_path / "test-video.mp4"),
                original_name="テスト動画",
            )
            db.session.add(video)
            db.session.commit()

            result = export_today_comments_to_md(
                output_dir=tmp_path,
                now=datetime(2026, 9, 8, 23, 0, 0),
            )

            content = Path(result).read_text(
                encoding="utf-8"
            )

            assert "新しいコメント" in content
            assert "古い内容" not in content
            assert "削除されるべき内容" not in content

    def test_jst_date_boundary(self, app, tmp_path):
        """日本時間の日付を基準にコメントが抽出される。"""
        with app.app_context():
            comment = Comment(
                video_id="test-video",
                media_type="video",
                content="JSTテスト",
                created_at=datetime(2026, 9, 8, 0, 30),
            )
            db.session.add(comment)
            db.session.commit()

            video = VideoDataModel(
                id="test-video",
                new_name="test-video.mp4",
                path=str(tmp_path / "test-video.mp4"),
                original_name="テスト動画",
            )
            db.session.add(video)
            db.session.commit()

            result = export_today_comments_to_md(
                output_dir=tmp_path,
                now=datetime(
                    2026, 9, 8, 1, 0,
                )
            )

            content = Path(result).read_text(
                encoding="utf-8"
            )

            assert "JSTテスト" in content
            assert "comments_2026-09-08.md" in str(result)


def test_export_directory_uses_root_and_relative_subdirectory(tmp_path, monkeypatch):
    root = tmp_path / "exports"
    monkeypatch.setenv("EXPORT_DIR", str(root))
    monkeypatch.setenv("DAILY_EXPORT_DIR", "daily")

    output_dir = get_export_directory("DAILY_EXPORT_DIR", "daily")

    assert output_dir == root / "daily"
    assert output_dir.is_dir()

def test_export_tag_comments_groups_channels_and_excludes_watch_dates(
    app, tmp_path,
):
    from unittest.mock import patch

    from app.models import Comment

    videos = [
        {
            "video_id": "video-a",
            "title": "Video A",
            "channel_id": "channel-a",
            "published_at": "2026-01-01T00:00:00Z",
        },
        {
            "video_id": "video-b",
            "title": "Video B",
            "channel_id": "channel-b",
            "published_at": "2026-01-02T00:00:00Z",
        },
    ]
    channels = [
        {"channel_id": "channel-a", "channel_title": "Channel A"},
        {"channel_id": "channel-b", "channel_title": "Channel B"},
    ]

    with app.app_context():
        db.session.add_all([
            Comment(
                video_id="video-a",
                author="User A",
                media_type="youtube",
                content="Aのコメント",
                created_at=datetime(2026, 1, 3, 10, 0),
            ),
            Comment(
                video_id="video-a",
                author="Guest",
                media_type="youtube",
                content="視聴日: 2026-01-03",
                created_at=datetime(2026, 1, 3, 11, 0),
            ),
            Comment(
                video_id="video-b",
                author="User B",
                media_type="youtube",
                content="Bのコメント",
                created_at=datetime(2026, 1, 4, 10, 0),
            ),
        ])
        db.session.commit()

        from types import SimpleNamespace

        cache_db = SimpleNamespace(
            list_channel_ids_by_tag=lambda tag: ["channel-a", "channel-b"],
            list_all_channels=lambda: channels,
            count_videos=lambda **kwargs: len(videos),
            list_video_details=lambda **kwargs: videos,
        )

        with patch(
            "myutils.youtube_api.youtube_db.YouTubeDB",
            return_value=cache_db,
        ):
            result = export_tag_comments_to_md("お気に入り", output_dir=tmp_path)

        output = Path(result["file_path"])
        content = output.read_text(encoding="utf-8")

        assert output.name == "comments_tag_お気に入り.md"
        assert result["channel_count"] == 2
        assert result["video_count"] == 2
        assert result["comment_count"] == 2
        assert "## Channel A" in content
        assert "## Channel B" in content
        assert "### Video A" in content
        assert "### Video B" in content
        assert "Aのコメント" in content
        assert "Bのコメント" in content
        assert "視聴日: 2026-01-03" not in content


def test_export_tag_comments_rejects_unknown_tag(app, tmp_path):
    from unittest.mock import patch

    with app.app_context():
        from types import SimpleNamespace

        cache_db = SimpleNamespace(
            list_channel_ids_by_tag=lambda tag: [],
        )
        with patch(
            "myutils.youtube_api.youtube_db.YouTubeDB",
            return_value=cache_db,
        ):
            try:
                export_tag_comments_to_md("unknown", output_dir=tmp_path)
            except ValueError as exc:
                assert "チャンネル" in str(exc)
            else:
                raise AssertionError("ValueError was not raised")



