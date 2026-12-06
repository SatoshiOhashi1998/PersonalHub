"""MyProgressの習慣マスタ・習慣記録API。"""

from datetime import date, datetime

from flask import request
from sqlalchemy.exc import IntegrityError

from app.models import db, Habit, HabitRecord, JST
from app.notes.habit_manager import (
    update_habit_weekly_note,
    update_habit_weekly_notes,
)
from app.utils.api_response import success, error


def _parse_date(value, field_name="date"):
    if not isinstance(value, str):
        raise ValueError(f"{field_name}はYYYY-MM-DD形式で指定してください。")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field_name}はYYYY-MM-DD形式で指定してください。") from exc


def _parse_record_fields(payload, existing=None):
    record_type = payload.get("record_type", getattr(existing, "record_type", "duration") or "duration")
    if record_type not in ("duration", "count"):
        raise ValueError("record_typeはdurationまたはcountを指定してください。")
    raw_value = payload.get("value")
    if raw_value is None:
        raw_value = payload.get("duration_minutes", getattr(existing, "duration_minutes", None)) if record_type == "duration" else payload.get("count_value", getattr(existing, "count_value", None))
    if isinstance(raw_value, bool) or not isinstance(raw_value, int) or raw_value <= 0:
        label = "duration_minutes" if record_type == "duration" else "count_value"
        raise ValueError(f"{label}は1以上の整数で指定してください。")
    memo = payload.get("memo", getattr(existing, "memo", "") or "")
    if memo is None:
        memo = ""
    if not isinstance(memo, str) or len(memo) > 2000:
        raise ValueError("メモは2000文字以内で入力してください。")
    return record_type, (raw_value if record_type == "duration" else 0), (raw_value if record_type == "count" else None), memo.strip()


def _sync_notes(record_dates):
    dates = [value for value in record_dates if value is not None]
    if dates:
        update_habit_weekly_notes(dates)


def register_habit_routes(api_bp):
    """習慣記録APIルートを登録する。"""

    @api_bp.route("/api/my-progress/habits", methods=["GET", "POST"])
    def habits_collection():
        if request.method == "GET":
            include_inactive = request.args.get("include_inactive", "false").lower() == "true"
            query = Habit.query
            if not include_inactive:
                query = query.filter_by(is_active=True)
            habits = query.order_by(Habit.name.asc()).all()
            return success({"habits": [habit.to_dict() for habit in habits]})

        payload = request.get_json(silent=True) or {}
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            return error("習慣名を入力してください。", 400)
        name = name.strip()
        if len(name) > 100:
            return error("習慣名は100文字以内で入力してください。", 400)

        # 同名の習慣が論理削除済みなら、新規作成せず既存レコードを再有効化する。
        # これにより過去のHabitRecordとの紐付けを維持できる。
        existing_habit = Habit.query.filter_by(name=name).first()
        if existing_habit is not None:
            if existing_habit.is_active:
                return error("同じ習慣名は既に登録されています。", 409)

            record_dates = [
                row[0] for row in
                db.session.query(HabitRecord.record_date)
                .filter(HabitRecord.habit_id == existing_habit.id)
                .distinct()
                .all()
            ]
            existing_habit.is_active = True
            existing_habit.deleted_at = None
            existing_habit.updated_at = datetime.now(JST)
            db.session.commit()

            try:
                _sync_notes(record_dates)
            except Exception as exc:
                return error(
                    f"習慣は再登録されましたが、Weekly Noteの更新に失敗しました: {exc}",
                    500,
                )

            return success(
                {"habit": existing_habit.to_dict()},
                "削除済みの習慣を再登録しました。過去の記録も引き継いでいます。",
            )

        habit = Habit(name=name)
        db.session.add(habit)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return error("同じ習慣名は既に登録されています。", 409)

        return success({"habit": habit.to_dict()}, "習慣を登録しました。", 201)

    @api_bp.route("/api/my-progress/habits/<int:habit_id>", methods=["PUT", "PATCH", "DELETE"])
    def habit_item(habit_id):
        habit = Habit.query.get(habit_id)
        if habit is None:
            return error("習慣が見つかりません。", 404)

        if request.method == "DELETE":
            if not habit.is_active:
                return success({"habit": habit.to_dict()}, "既に削除されています。")
            record_dates = [
                row[0] for row in
                db.session.query(HabitRecord.record_date)
                .filter(HabitRecord.habit_id == habit.id)
                .distinct()
                .all()
            ]
            habit.is_active = False
            habit.deleted_at = datetime.now(JST)
            db.session.commit()
            try:
                _sync_notes(record_dates)
            except Exception as exc:
                return error(f"習慣は削除されましたが、Weekly Noteの更新に失敗しました: {exc}", 500)
            return success({"habit": habit.to_dict()}, "習慣を削除しました。")

        payload = request.get_json(silent=True) or {}
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            return error("習慣名を入力してください。", 400)
        name = name.strip()
        if len(name) > 100:
            return error("習慣名は100文字以内で入力してください。", 400)

        record_dates = [
            row[0] for row in
            db.session.query(HabitRecord.record_date)
            .filter(HabitRecord.habit_id == habit.id)
            .distinct()
            .all()
        ]
        habit.name = name
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return error("同じ習慣名は既に登録されています。", 409)

        try:
            _sync_notes(record_dates)
        except Exception as exc:
            return error(f"習慣名は変更されましたが、Weekly Noteの更新に失敗しました: {exc}", 500)
        return success({"habit": habit.to_dict()}, "習慣名を変更しました。")

    @api_bp.route("/api/my-progress/habit-records", methods=["GET", "POST"])
    def habit_records_collection():
        if request.method == "GET":
            start_value = request.args.get("start")
            end_value = request.args.get("end")
            if not start_value or not end_value:
                return error("startとendをYYYY-MM-DD形式で指定してください。", 400)
            try:
                start = _parse_date(start_value, "start")
                end = _parse_date(end_value, "end")
            except ValueError as exc:
                return error(str(exc), 400)
            if start > end:
                return error("startはend以前の日付にしてください。", 400)

            records = (
                HabitRecord.query
                .filter(
                    HabitRecord.record_date >= start,
                    HabitRecord.record_date <= end,
                )
                .order_by(HabitRecord.record_date.asc(), HabitRecord.id.asc())
                .all()
            )
            return success({"records": [record.to_dict() for record in records]})

        payload = request.get_json(silent=True) or {}
        try:
            habit_id = int(payload.get("habit_id"))
            record_date = _parse_date(payload.get("date"))
            record_type, duration, count_value, memo = _parse_record_fields(payload)
        except (TypeError, ValueError) as exc:
            return error(str(exc), 400)

        habit = Habit.query.filter_by(id=habit_id, is_active=True).first()
        if habit is None:
            return error("有効な習慣を選択してください。", 400)

        record = HabitRecord(
            habit_id=habit.id,
            record_date=record_date,
            duration_minutes=duration,
            record_type=record_type,
            count_value=count_value,
            memo=memo,
        )
        db.session.add(record)
        db.session.commit()
        try:
            update_habit_weekly_note(record_date)
        except Exception as exc:
            return error(f"記録は保存されましたが、Weekly Noteの更新に失敗しました: {exc}", 500)
        return success({"record": record.to_dict()}, "習慣記録を登録しました。", 201)

    @api_bp.route("/api/my-progress/habit-records/<int:record_id>", methods=["PUT", "PATCH", "DELETE"])
    def habit_record_item(record_id):
        record = HabitRecord.query.get(record_id)
        if record is None:
            return error("習慣記録が見つかりません。", 404)

        old_date = record.record_date
        if request.method == "DELETE":
            db.session.delete(record)
            db.session.commit()
            try:
                _sync_notes([old_date])
            except Exception as exc:
                return error(f"記録は削除されましたが、Weekly Noteの更新に失敗しました: {exc}", 500)
            return success({"id": record_id}, "習慣記録を削除しました。")

        payload = request.get_json(silent=True) or {}
        try:
            habit_id = int(payload.get("habit_id", record.habit_id))
            record_date = _parse_date(payload.get("date", record.record_date.isoformat()))
            record_type, duration, count_value, memo = _parse_record_fields(payload, record)
        except (TypeError, ValueError) as exc:
            return error(str(exc), 400)

        habit = Habit.query.filter_by(id=habit_id).first()
        if habit is None or (not habit.is_active and habit_id != record.habit_id):
            return error("有効な習慣を選択してください。", 400)

        record.habit_id = habit.id
        record.record_date = record_date
        record.duration_minutes = duration
        record.record_type = record_type
        record.count_value = count_value
        record.memo = memo
        db.session.commit()
        try:
            _sync_notes([old_date, record_date])
        except Exception as exc:
            return error(f"記録は更新されましたが、Weekly Noteの更新に失敗しました: {exc}", 500)
        return success({"record": record.to_dict()}, "習慣記録を更新しました。")

    @api_bp.route("/api/my-progress/habits/export", methods=["POST"])
    def export_habit_weekly_note():
        payload = request.get_json(silent=True) or {}
        try:
            target_date = _parse_date(payload.get("date")) if payload.get("date") else datetime.now(JST).date()
            result = update_habit_weekly_note(target_date)
            return success(result, "Weekly Noteを更新しました。")
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            return error(f"Weekly Noteの更新に失敗しました: {exc}", 500)
