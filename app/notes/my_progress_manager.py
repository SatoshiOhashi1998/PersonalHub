"""Weekly NoteのMyProgressセクションを更新する。"""

import os
import re
from collections import defaultdict
from datetime import date, datetime

from myutils.markdown.note_processor import Vault
from myutils.markdown.utils import MarkdownUtils

from app.models import Habit, HabitRecord, Comment, JST


_WATCH_DATE_PATTERN = re.compile(
    r"視聴日:\s*(\d{4}-\d{2}-\d{2})(?:\s+(\d+)\s*回)?"
)


def _parse_watch_comment(content):
    if not content:
        return None
    match = _WATCH_DATE_PATTERN.search(content)
    if not match:
        return None
    try:
        watched_on = date.fromisoformat(match.group(1))
    except ValueError:
        return None
    count = int(match.group(2)) if match.group(2) else 1
    return watched_on, count


def _format_duration(seconds):
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _collect_youtube_tag_times(start_date, end_date):
    """YouTubeキャッシュと視聴日コメントからタグ別推定視聴時間を集計する。"""
    from myutils.youtube_api.youtube_db import YouTubeDB

    cache_db = YouTubeDB()
    channels = cache_db.list_all_channels()
    channel_ids = list(dict.fromkeys(
        channel.get("channel_id")
        for channel in channels
        if channel.get("channel_id")
    ))

    if not channel_ids:
        return {}

    total = cache_db.count_videos(channel_ids=channel_ids)
    if total <= 0:
        return {}

    videos = cache_db.list_video_details(
        limit=total,
        offset=0,
        channel_ids=channel_ids,
        sort_by="published_at",
        sort_order="desc",
    )
    video_by_id = {
        video["video_id"]: video
        for video in videos
        if video.get("video_id")
    }
    video_ids = list(video_by_id)
    comments = []
    for offset in range(0, len(video_ids), 500):
        chunk = video_ids[offset:offset + 500]
        comments.extend(
            Comment.query.filter(
                Comment.video_id.in_(chunk),
                Comment.media_type == "youtube",
            )
            .order_by(Comment.created_at.asc(), Comment.id.asc())
            .all()
        )

    seconds_by_video = defaultdict(int)
    for comment in comments:
        parsed = _parse_watch_comment(comment.content)
        if parsed is None:
            continue
        watched_on, count = parsed
        if watched_on < start_date or watched_on > end_date or count <= 0:
            continue

        video = video_by_id.get(comment.video_id)
        duration = video.get("duration") if video else None
        if isinstance(duration, (int, float)) and duration >= 0:
            seconds_by_video[comment.video_id] += int(duration) * count

    channel_tags = defaultdict(set)
    for channel in channels:
        channel_id = channel.get("channel_id")
        for tag in channel.get("tags") or []:
            if isinstance(tag, str) and tag.strip():
                channel_tags[tag.strip()].add(channel_id)

    seconds_by_tag = defaultdict(int)
    for video_id, seconds in seconds_by_video.items():
        video = video_by_id[video_id]
        channel_id = video.get("channel_id")
        for tag, tagged_channel_ids in channel_tags.items():
            if channel_id in tagged_channel_ids:
                seconds_by_tag[tag] += seconds

    return dict(seconds_by_tag)


def _render_habits(start_date, end_date):
    records = (
        HabitRecord.query
        .join(Habit, HabitRecord.habit_id == Habit.id)
        .filter(
            HabitRecord.record_date >= start_date,
            HabitRecord.record_date <= end_date,
        )
        .order_by(Habit.name.asc(), HabitRecord.record_date.asc())
        .all()
    )

    grouped = defaultdict(lambda: defaultdict(int))
    names = {}
    for record in records:
        if record.habit is None:
            continue
        names[record.habit_id] = record.habit.name
        grouped[record.habit_id][record.record_date] += record.duration_minutes

    sections = []
    for habit_id in sorted(grouped, key=lambda item: names[item].casefold()):
        lines = [f"#### {names[habit_id]}", ""]
        for record_date in sorted(grouped[habit_id]):
            lines.append(
                f"- {record_date:%Y-%m-%d}: {grouped[habit_id][record_date]}分"
            )
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def update_my_progress_weekly_note(target_date=None):
    """指定日を含む週のYouTube視聴履歴と習慣記録をWeekly Noteへ出力する。"""
    if target_date is None:
        target_date = datetime.now(JST)
    elif isinstance(target_date, date) and not isinstance(target_date, datetime):
        target_date = datetime.combine(target_date, datetime.min.time(), tzinfo=JST)

    start, end, year, week_num = MarkdownUtils.calculate_week_range(
        target_date,
        start_of_week="monday",
    )
    start_date = start.date()
    end_date = end.date()

    weekly_dir = os.getenv("WEEKLY_NOTE_DIR")
    if not weekly_dir:
        raise ValueError("WEEKLY_NOTE_DIRが環境変数に設定されていません。")

    os.makedirs(weekly_dir, exist_ok=True)
    file_name = f"{year}-W{week_num:02d}.md"
    file_path = os.path.join(weekly_dir, file_name)
    if not os.path.exists(file_path):
        with open(file_path, "w", encoding="utf-8") as file:
            file.write("")

    note = Vault(weekly_dir).get_note(file_name)

    tag_times = _collect_youtube_tag_times(start_date, end_date)
    youtube_lines = [
        f"- {tag}: {_format_duration(seconds)}"
        for tag, seconds in sorted(tag_times.items(), key=lambda item: item[0].casefold())
    ]
    if not youtube_lines:
        youtube_lines = ["- 視聴記録はありません。"]

    habit_content = _render_habits(start_date, end_date)
    if not habit_content:
        habit_content = "習慣記録はありません。"

    content = (
        "## YouTube視聴履歴\n\n"
        + "\n".join(youtube_lines)
        + "\n\n## 習慣記録\n\n"
        + habit_content
    )

    has_h1 = any(
        re.fullmatch(r"#\s+MyProgress\s*", line)
        for line in note.content.splitlines()
    )
    if has_h1:
        note.replace_heading_content("MyProgress", content)
    else:
        current = note.content.rstrip()
        addition = f"# MyProgress\n\n{content}"
        note.content = f"{current}\n\n{addition}".lstrip()
        note.save()

    return {
        "file_name": file_name,
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "tag_count": len(tag_times),
    }
