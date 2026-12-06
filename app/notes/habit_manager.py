"""習慣記録をWeekly NoteのMyProgress見出しへ出力する。"""

import os
import re
from collections import defaultdict
from datetime import date, datetime

from myutils.markdown.note_processor import Vault
from myutils.markdown.utils import MarkdownUtils

from app.models import Habit, HabitRecord, JST


MY_PROGRESS_HEADING = "MyProgress"


def _week_context(target_date):
    if isinstance(target_date, datetime):
        value = target_date
    else:
        value = datetime.combine(target_date, datetime.min.time())

    start, end, year, week_num = MarkdownUtils.calculate_week_range(
        value,
        start_of_week="monday",
    )
    return start.date(), end.date(), year, week_num


def _render_habit_records(records):
    grouped = defaultdict(list)
    names = {}

    for record in records:
        if record.habit is None:
            continue
        names[record.habit_id] = record.habit.name
        grouped[record.habit_id].append(record)

    sections = []
    ordered_habits = sorted(grouped, key=lambda habit_id: names[habit_id].casefold())
    for habit_id in ordered_habits:
        lines = [f"#### {names[habit_id]}", ""]
        for record in sorted(grouped[habit_id], key=lambda item: (item.record_date, item.id)):
            if getattr(record, "record_type", "duration") == "count":
                value_text = f"{record.count_value or 0}回"
            else:
                value_text = f"{record.duration_minutes}分"
            line = f"- {record.record_date:%Y-%m-%d}: {value_text}"
            memo = getattr(record, "memo", None)
            if memo:
                line += f"（{memo.replace(chr(10), ' ')}）"
            lines.append(line)
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def update_habit_weekly_note(target_date=None):
    """指定日を含む週のWeekly Noteを更新する。"""
    if target_date is None:
        target_date = datetime.now(JST).date()

    weekly_dir = os.getenv("WEEKLY_NOTE_DIR")
    if not weekly_dir:
        raise ValueError("WEEKLY_NOTE_DIRが環境変数に設定されていません。")

    start_date, end_date, year, week_num = _week_context(target_date)
    file_name = f"{year}-W{week_num:02d}.md"
    os.makedirs(weekly_dir, exist_ok=True)
    file_path = os.path.join(weekly_dir, file_name)

    if not os.path.exists(file_path):
        with open(file_path, "w", encoding="utf-8") as file:
            file.write("")

    vault = Vault(weekly_dir)
    note = vault.get_note(file_name)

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
    new_content = _render_habit_records(records)

    # H1だけを対象とする。H2以下に同名の見出しがあっても対象にしない。
    has_h1 = any(
        re.fullmatch(r"#\s+MyProgress\s*", line)
        for line in note.content.splitlines()
    )

    if has_h1:
        note.replace_heading_content(MY_PROGRESS_HEADING, new_content)
    else:
        current = note.content.rstrip()
        addition = f"# {MY_PROGRESS_HEADING}"
        if new_content:
            addition += f"\n\n{new_content}"
        note.content = f"{current}\n\n{addition}".lstrip()
        note.save()

    return {
        "file_name": file_name,
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "record_count": len(records),
    }


def update_habit_weekly_notes(record_dates):
    """複数の日付に関係するWeekly Noteを重複なく更新する。"""
    results = []
    seen = set()

    for record_date in record_dates:
        if isinstance(record_date, str):
            record_date = date.fromisoformat(record_date)
        _, _, year, week_num = _week_context(record_date)
        key = (year, week_num)
        if key in seen:
            continue
        seen.add(key)
        results.append(update_habit_weekly_note(record_date))

    return results
