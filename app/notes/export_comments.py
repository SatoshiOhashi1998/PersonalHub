import re
import os
import unicodedata
from pathlib import Path
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.models import Comment, VideoDataModel, MusicDataModel
from app.youtube.youtube_api import fetch_youtube_video_info


JST = ZoneInfo("Asia/Tokyo")


def get_export_directory(environment_key, default_subdirectory):
    """EXPORT_DIR配下の用途別出力ディレクトリを取得する。"""
    root_dir = os.getenv("EXPORT_DIR")
    if not root_dir:
        raise ValueError("EXPORT_DIRが環境変数に設定されていません。")

    relative_dir = os.getenv(environment_key, default_subdirectory)
    if not relative_dir:
        raise ValueError(f"{environment_key}が環境変数に設定されていません。")

    output_dir = Path(root_dir) / relative_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def is_watch_date_comment(content: str) -> bool:
    """
    コメント本文に有効な「視聴日: YYYY-MM-DD」が含まれるか判定する。

    日付の後ろに視聴回数やメモなどが続いていても視聴記録として扱う。
    """
    if not content:
        return False

    match = re.search(
        r"視聴日:\s*(\d{4}-\d{2}-\d{2})",
        content,
    )

    if not match:
        return False

    try:
        datetime.strptime(match.group(1), "%Y-%m-%d")
        return True
    except ValueError:
        return False


def get_comment_media_name(comment):
    media_type = comment.media_type or "video"

    if media_type == "video":
        item = VideoDataModel.query.get(comment.video_id)

        if item:
            return item.original_name

        return comment.video_id

    elif media_type == "audio":
        item = MusicDataModel.query.get(comment.video_id)

        if item:
            return item.original_name

        return comment.video_id

    elif media_type == "youtube":
        try:
            yt_info = fetch_youtube_video_info(comment.video_id)

            if yt_info:
                return yt_info.get(
                    "filetitle",
                    comment.video_id,
                )

        except Exception as e:
            print(
                f"YouTube video info fetch error "
                f"for ID {comment.video_id}: {e}"
            )

        return comment.video_id

    return comment.video_id


def export_comments_to_md(output_dir=None, target_date=None):
    """
    指定した日のコメントを取得し、Markdownファイルとして出力する。

    呼び出し元で Flask アプリケーションコンテキスト内に
    入っている必要があります。

    Args:
        output_dir:
            Markdownファイルの出力先。
            Noneの場合はEXPORT_DIR / DAILY_EXPORT_DIRを使用する。

        target_date:
            出力対象の日付。
            date型またはdatetime型を指定する。

    Returns:
        str:
            出力したMarkdownファイルのパス。

    - 日付は日本時間（JST）を基準とする
    - コメントが0件でもMarkdownファイルを作成する
    - 既存のMarkdownファイルがあれば完全に上書きする
    - コメント本文は複数行・空行を含めて引用ブロックとして出力する
    - 見出しはUnicode NFC形式に正規化する
    """
    if not output_dir:
        output_dir = get_export_directory("DAILY_EXPORT_DIR", "daily")

    if target_date is None:
        raise ValueError("target_dateを指定してください。")

    if isinstance(target_date, datetime):
        target_date = target_date.date()

    if not isinstance(target_date, date):
        raise TypeError(
            "target_dateはdate型またはdatetime型で指定してください。"
        )

    os.makedirs(output_dir, exist_ok=True)

    start_dt = datetime.combine(
        target_date,
        time.min,
        tzinfo=JST,
    )
    end_dt = start_dt + timedelta(days=1)

    comments = (
        Comment.query
        .filter(
            Comment.created_at >= start_dt,
            Comment.created_at < end_dt,
        )
        .order_by(Comment.created_at.asc())
        .all()
    )

    if not comments:
        print(f"{target_date.isoformat()}のコメントはありません。")

    filename = f"comments_{target_date.isoformat()}.md"
    file_path = os.path.join(output_dir, filename)

    md_lines = [
        "---",
        f"created: {target_date.isoformat()}",
        "---",
        "",
        f"# 本日のコメントまとめ ({target_date.isoformat()})",
        "",
        f"合計コメント数: **{len(comments)}件**",
        "",
    ]

    # コメントを視聴記録と通常コメントに分類
    watch_comments = [
        c for c in comments
        if is_watch_date_comment(c.content)
    ]

    normal_comments = [
        c for c in comments
        if not is_watch_date_comment(c.content)
    ]

    # コメント1件分のMarkdown出力
    def append_comment(c):
        time_str = c.created_at.strftime("%H:%M:%S")
        media_type = c.media_type or "video"

        media_name = get_comment_media_name(c)
        media_name = unicodedata.normalize("NFC", media_name)

        watch_url = (
            f"http://localhost:5000/react/MediaPlayer/watch"
            f"?v={c.video_id}&type={media_type}"
        )

        quoted_content = "\n".join(
            f"> {line}"
            for line in c.content.splitlines()
        )

        md_lines.append(f"### {media_name}")
        md_lines.append(
            f"- **URL**: [{watch_url}]({watch_url})"
        )
        md_lines.append(f"- **時間**: {time_str}")
        md_lines.append("- **内容**:")
        md_lines.append(quoted_content)
        md_lines.append("")

    # 視聴記録を出力
    md_lines.append("## 視聴記録")
    md_lines.append("")

    for c in watch_comments:
        append_comment(c)

    # 通常コメントを出力
    md_lines.append("## 通常コメント")
    md_lines.append("")

    for c in normal_comments:
        append_comment(c)

    with open(file_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))

    print(f"Markdownを出力しました: {file_path}")

    return file_path


def export_today_comments_to_md(output_dir=None, now=None):
    """
    本日のコメントを取得し、Markdownファイルとして出力する。

    内部ではexport_comments_to_md()を使用する。

    Args:
        output_dir:
            Markdownファイルの出力先。
            Noneの場合は環境変数 EXPORT_DIR を使用する。

        now:
            現在日時。
            テスト時などに指定可能。
            Noneの場合は現在のJSTを使用する。

    Returns:
        export_comments_to_md()の戻り値。
    """
    if now is None:
        now = datetime.now(JST)

    return export_comments_to_md(
        output_dir=output_dir,
        target_date=now.date(),
    )


def export_channel_comments_to_md(channel_id, output_dir=None):
    """指定チャンネルのYouTube動画に紐づくPersonalHubコメントをMarkdown出力する。"""
    from myutils.youtube_api.youtube_db import YouTubeDB

    if not output_dir:
        output_dir = get_export_directory("CHANNEL_EXPORT_DIR", "channels")
    else:
        Path(output_dir).mkdir(parents=True, exist_ok=True)

    cache_db = YouTubeDB()
    channel = cache_db.get_channel_details_by_id(channel_id)
    if channel is None:
        raise ValueError("指定したチャンネルは動画キャッシュに存在しません。")

    video_count = cache_db.count_videos(channel_id=channel_id)
    videos = cache_db.list_video_details(
        limit=max(video_count, 1),
        offset=0,
        channel_id=channel_id,
        sort_by="published_at",
        sort_order="asc",
    )
    video_ids = [video["video_id"] for video in videos]

    comments = []
    if video_ids:
        comments = (
            Comment.query
            .filter(
                Comment.video_id.in_(video_ids),
                Comment.media_type == "youtube",
            )
            .order_by(Comment.created_at.asc(), Comment.id.asc())
            .all()
        )

    # 「視聴日: YYYY-MM-DD」を含むコメントは視聴記録用のため、
    # チャンネルコメントのMarkdown出力対象から除外する。
    comments = [
        comment for comment in comments
        if not is_watch_date_comment(comment.content)
    ]

    comments_by_video = {}
    for comment in comments:
        comments_by_video.setdefault(comment.video_id, []).append(comment)

    def safe_filename(value):
        value = unicodedata.normalize("NFC", str(value or "channel"))
        value = re.sub(r'[\\\\/:*?"<>|]+', "_", value).strip(" ._")
        return value or "channel"

    channel_title = channel.get("channel_title") or channel_id
    filename = f"comments_{safe_filename(channel_title)}.md"
    file_path = Path(output_dir) / filename

    lines = [
        "---",
        f'channel_id: "{channel_id}"',
        f'channel_title: "{str(channel_title).replace(chr(34), chr(39))}"',
        f"created: {datetime.now(JST).date().isoformat()}",
        f"video_count: {len(videos)}",
        f"comment_count: {len(comments)}",
        "---",
        "",
        f"# {channel_title}",
        "",
        f"- 動画数: {len(videos)}件",
        f"- コメント数: {len(comments)}件",
        "",
    ]

    for video in videos:
        video_comments = comments_by_video.get(video["video_id"], [])
        if not video_comments:
            continue

        title = unicodedata.normalize("NFC", str(video.get("title") or video["video_id"]))
        video_url = f"https://www.youtube.com/watch?v={video['video_id']}"
        lines.extend([
            f"## {title}",
            "",
            f"- 動画URL: {video_url}",
            f"- 公開日時: {video.get('published_at') or '不明'}",
            f"- コメント数: {len(video_comments)}件",
            "",
        ])

        for comment in video_comments:
            created_at = comment.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=JST)
            else:
                created_at = created_at.astimezone(JST)
            lines.extend([
                f"### {created_at:%Y-%m-%d %H:%M:%S} - {comment.author or 'ゲスト'}",
                "",
                comment.content or "",
                "",
            ])

    file_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {
        "channel_id": channel_id,
        "channel_title": channel_title,
        "video_count": len(videos),
        "comment_count": len(comments),
        "file_path": str(file_path),
    }

def export_tag_comments_to_md(tag, output_dir=None):
    """指定タグが付いた全チャンネルのYouTubeコメントをMarkdown出力する。"""
    from myutils.youtube_api.youtube_db import YouTubeDB

    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("タグを指定してください。")
    tag = tag.strip()

    if not output_dir:
        output_dir = get_export_directory("CHANNEL_EXPORT_DIR", "channels")
    else:
        Path(output_dir).mkdir(parents=True, exist_ok=True)

    cache_db = YouTubeDB()
    channel_ids = cache_db.list_channel_ids_by_tag(tag)
    if not channel_ids:
        raise ValueError("指定したタグが登録されたチャンネルはありません。")

    channel_id_set = set(channel_ids)
    channels = [
        channel for channel in cache_db.list_all_channels()
        if channel.get("channel_id") in channel_id_set
    ]
    channel_by_id = {
        channel["channel_id"]: channel
        for channel in channels
    }

    video_count = cache_db.count_videos(channel_ids=channel_ids)
    videos = cache_db.list_video_details(
        limit=max(video_count, 1),
        offset=0,
        channel_ids=channel_ids,
        sort_by="published_at",
        sort_order="asc",
    )
    video_ids = list(dict.fromkeys(video["video_id"] for video in videos))

    comments = []
    if video_ids:
        comments = (
            Comment.query
            .filter(
                Comment.video_id.in_(video_ids),
                Comment.media_type == "youtube",
            )
            .order_by(Comment.created_at.asc(), Comment.id.asc())
            .all()
        )

    comments = [
        comment for comment in comments
        if not is_watch_date_comment(comment.content)
    ]

    comments_by_video = {}
    for comment in comments:
        comments_by_video.setdefault(comment.video_id, []).append(comment)

    videos_by_channel = {}
    for video in videos:
        videos_by_channel.setdefault(video["channel_id"], []).append(video)

    def safe_filename(value):
        value = unicodedata.normalize("NFC", str(value or "tag"))
        value = re.sub(r'[\\\\/:*?"<>|]+', "_", value).strip(" ._")
        return value or "tag"

    filename = f"comments_tag_{safe_filename(tag)}.md"
    file_path = Path(output_dir) / filename

    lines = [
        "---",
        f'tag: "{tag.replace(chr(34), chr(39))}"',
        f"created: {datetime.now(JST).date().isoformat()}",
        f"channel_count: {len(channel_ids)}",
        f"video_count: {len(videos)}",
        f"comment_count: {len(comments)}",
        "---",
        "",
        f"# タグ: {tag}",
        "",
        f"- チャンネル数: {len(channel_ids)}件",
        f"- 動画数: {len(videos)}件",
        f"- コメント数: {len(comments)}件",
        "",
    ]

    for channel_id in channel_ids:
        channel = channel_by_id.get(channel_id, {})
        channel_title = channel.get("channel_title") or channel_id
        channel_videos = videos_by_channel.get(channel_id, [])
        channel_comment_count = sum(
            len(comments_by_video.get(video["video_id"], []))
            for video in channel_videos
        )
        if channel_comment_count == 0:
            continue

        lines.extend([
            f"## {channel_title}",
            "",
            f"- チャンネルURL: https://www.youtube.com/channel/{channel_id}",
            f"- コメント数: {channel_comment_count}件",
            "",
        ])

        for video in channel_videos:
            video_comments = comments_by_video.get(video["video_id"], [])
            if not video_comments:
                continue

            title = unicodedata.normalize(
                "NFC",
                str(video.get("title") or video["video_id"]),
            )
            video_url = f"https://www.youtube.com/watch?v={video['video_id']}"
            lines.extend([
                f"### {title}",
                "",
                f"- 動画URL: {video_url}",
                f"- 公開日時: {video.get('published_at') or '不明'}",
                f"- コメント数: {len(video_comments)}件",
                "",
            ])

            for comment in video_comments:
                created_at = comment.created_at
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=JST)
                else:
                    created_at = created_at.astimezone(JST)
                lines.extend([
                    f"#### {created_at:%Y-%m-%d %H:%M:%S} - {comment.author or 'ゲスト'}",
                    "",
                    comment.content or "",
                    "",
                ])

    file_path.write_text("\\n".join(lines).rstrip() + "\\n", encoding="utf-8")
    return {
        "tag": tag,
        "channel_count": len(channel_ids),
        "video_count": len(videos),
        "comment_count": len(comments),
        "file_path": str(file_path),
    }

