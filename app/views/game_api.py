"""MyProgress World API: initialization, reward configuration and collection."""
import json
import re
from datetime import date, datetime, timedelta
from sqlalchemy.exc import IntegrityError

from flask import request
from app.models import db, JST, Habit, HabitRecord, Comment
from app.game_models import (
    GamePlayer, GameResource, GamePlayerResource, GameRewardRuleSet,
    GameRewardRule, GameRewardEvent, GameRewardEventItem,
    GameResourceTransaction, GamePlot, GameBuilding, GamePlacedBuilding,
)
from app.utils.api_response import success, error

RESOURCES = [
    ("wood", "木材", "建築に使う基本資源", 10),
    ("stone", "石材", "道路や石造建築に使う資源", 20),
    ("food", "食料", "街の生活を支える資源", 30),
    ("knowledge", "知識", "研究や新施設の解放に使う資源", 40),
    ("coin", "コイン", "購入や装飾に使う通貨", 50),
]
WATCH_PATTERN = re.compile(r"視聴日:\\s*(\\d{4}-\\d{2}-\\d{2})(?:\\s+(\\d+)\\s*回)?")


def _today_jst():
    return datetime.now(JST).date()


def _ensure_game():
    player = GamePlayer.query.order_by(GamePlayer.id.asc()).first()
    if player is None:
        player = GamePlayer()
        db.session.add(player)
        db.session.flush()

    for code, name, description, order in RESOURCES:
        resource = GameResource.query.filter_by(code=code).first()
        if resource is None:
            resource = GameResource(code=code, name=name, description=description, sort_order=order)
            db.session.add(resource)
            db.session.flush()
        balance = GamePlayerResource.query.filter_by(player_id=player.id, resource_id=resource.id).first()
        if balance is None:
            db.session.add(GamePlayerResource(player_id=player.id, resource_id=resource.id, amount=0))

    if GameRewardRuleSet.query.count() == 0:
        db.session.add(GameRewardRuleSet(version=1, effective_from=_today_jst()))

    if GamePlot.query.filter_by(player_id=player.id).count() == 0:
        for y in range(5):
            for x in range(5):
                unlocked = x == 2 and y == 2
                db.session.add(GamePlot(
                    player_id=player.id, plot_code=f"plot-{x}-{y}",
                    grid_x=x, grid_y=y, is_unlocked=unlocked,
                    unlocked_at=datetime.now(JST) if unlocked else None,
                ))

    defaults = [
        ("house", "住宅", "residential", "住人の暮らす住宅"),
        ("farm", "農場", "production", "食料を生産する施設"),
        ("library", "図書館", "culture", "知識を象徴する施設"),
    ]
    for code, name, category, description in defaults:
        if GameBuilding.query.filter_by(code=code).first() is None:
            db.session.add(GameBuilding(code=code, name=name, category=category, description=description))
    db.session.commit()
    return player


def _active_rule_set(activity_date):
    return (
        GameRewardRuleSet.query
        .filter(GameRewardRuleSet.effective_from <= activity_date)
        .order_by(GameRewardRuleSet.effective_from.desc(), GameRewardRuleSet.version.desc())
        .first()
    )


def _apply_event(player, source_type, source_key, activity_date, source_keys, value=1):
    """Create one idempotent activity event and atomically apply its rewards."""
    if GameRewardEvent.query.filter_by(
        player_id=player.id, source_type=source_type, source_key=source_key
    ).first():
        return False

    rule_set = _active_rule_set(activity_date)
    if rule_set is None:
        return False

    rules = GameRewardRule.query.filter(
        GameRewardRule.rule_set_id == rule_set.id,
        GameRewardRule.source_type == source_type,
        GameRewardRule.source_key.in_(source_keys),
        GameRewardRule.enabled.is_(True),
    ).all() if source_keys else []

    event = GameRewardEvent(
        player_id=player.id, source_type=source_type, source_key=source_key,
        activity_date=activity_date, rule_set_id=rule_set.id,
    )
    db.session.add(event)
    db.session.flush()

    totals = {}
    for rule in rules:
        amount = rule.amount
        if rule.calculation == "per_unit":
            amount *= value // max(1, rule.unit_size)
        if amount > 0:
            totals[rule.resource_id] = totals.get(rule.resource_id, 0) + amount

    for resource_id, amount in totals.items():
        db.session.add(GameRewardEventItem(event_id=event.id, resource_id=resource_id, amount=amount))
        balance = GamePlayerResource.query.filter_by(
            player_id=player.id, resource_id=resource_id
        ).with_for_update().first()
        if balance is None:
            balance = GamePlayerResource(player_id=player.id, resource_id=resource_id, amount=0)
            db.session.add(balance)
        balance.amount += amount
        db.session.add(GameResourceTransaction(
            player_id=player.id, resource_id=resource_id, amount=amount,
            transaction_type="activity_reward",
            reference_key=f"event:{event.id}:resource:{resource_id}",
        ))
    return True


def _collect_habits(player):
    processed = 0
    records = HabitRecord.query.order_by(HabitRecord.id.asc()).all()
    for record in records:
        value = record.count_value if record.record_type == "count" else record.duration_minutes
        value = value or 0
        if value <= 0:
            continue
        if _apply_event(
            player, "habit", str(record.id), record.record_date,
            [str(record.habit_id)], value,
        ):
            processed += 1
    return processed


def _collect_youtube(player):
    """Collect cached watch-comment units; each view unit has its own idempotency key."""
    try:
        from myutils.youtube_api.youtube_db import YouTubeDB
        cache_db = YouTubeDB()
        channels = cache_db.list_all_channels()
        channel_tags = {
            item.get("channel_id"): [tag.strip() for tag in (item.get("tags") or []) if isinstance(tag, str) and tag.strip()]
            for item in channels
        }
        channel_ids = list(channel_tags)
        if not channel_ids:
            return 0
        total = cache_db.count_videos(channel_ids=channel_ids)
        videos = []
        for offset in range(0, total, 500):
            videos.extend(cache_db.list_video_details(
                limit=min(500, total - offset), offset=offset,
                channel_ids=channel_ids, sort_by="published_at", sort_order="desc",
            ))
        video_channels = {video["video_id"]: video.get("channel_id") for video in videos}
        video_ids = list(video_channels)
        processed = 0
        for offset in range(0, len(video_ids), 500):
            chunk = video_ids[offset:offset + 500]
            comments = Comment.query.filter(Comment.video_id.in_(chunk)).order_by(Comment.id.asc()).all()
            for comment in comments:
                match = WATCH_PATTERN.search(comment.content or "")
                if not match:
                    continue
                try:
                    watched_on = date.fromisoformat(match.group(1))
                    count = int(match.group(2)) if match.group(2) else 1
                except (ValueError, TypeError):
                    continue
                if count <= 0:
                    continue
                tags = channel_tags.get(video_channels.get(comment.video_id), [])
                for unit in range(1, count + 1):
                    if _apply_event(
                        player, "youtube", f"{comment.id}:{unit}", watched_on, tags, 1
                    ):
                        processed += 1
        return processed
    except ImportError:
        return 0


def register_game_routes(api_bp):
    @api_bp.route("/api/my-progress/game", methods=["GET"])
    def get_game_state():
        try:
            player = _ensure_game()
            balances = GamePlayerResource.query.filter_by(player_id=player.id).all()
            resources = [{
                "code": row.resource.code, "name": row.resource.name,
                "description": row.resource.description, "amount": row.amount,
                "sort_order": row.resource.sort_order,
            } for row in balances]
            plots = [{
                "id": p.id, "plot_code": p.plot_code, "x": p.grid_x, "y": p.grid_y,
                "unlocked": p.is_unlocked,
            } for p in GamePlot.query.filter_by(player_id=player.id).order_by(GamePlot.grid_y, GamePlot.grid_x).all()]
            buildings = [{
                "id": b.id, "code": b.code, "name": b.name,
                "category": b.category, "description": b.description,
            } for b in GameBuilding.query.filter_by(is_active=True).order_by(GameBuilding.id).all()]
            placed = [{
                "id": b.id, "building_id": b.building_id, "building_code": b.building.code,
                "plot_id": b.plot_id, "x": b.grid_x, "y": b.grid_y,
                "rotation": b.rotation, "level": b.level,
            } for b in GamePlacedBuilding.query.filter_by(player_id=player.id).all()]
            ruleset = _active_rule_set(date.today())
            return success({
                "player_id": player.id, "resources": resources, "plots": plots,
                "buildings": buildings, "placed_buildings": placed,
                "reward_rule_version": ruleset.version if ruleset else None,
            })
        except Exception as exc:
            db.session.rollback()
            return error(f"ゲームデータの取得に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/reward-settings", methods=["GET", "PUT"])
    def game_reward_settings():
        try:
            player = _ensure_game()
            if request.method == "GET":
                ruleset = _active_rule_set(date.today())
                rules = GameRewardRule.query.filter_by(rule_set_id=ruleset.id).all() if ruleset else []
                habits = Habit.query.order_by(Habit.name.asc()).all()
                from myutils.youtube_api.youtube_db import YouTubeDB
                try:
                    channels = YouTubeDB().list_all_channels()
                    tags = sorted({tag.strip() for channel in channels for tag in (channel.get("tags") or []) if isinstance(tag, str) and tag.strip()}, key=str.casefold)
                except Exception:
                    tags = []
                return success({
                    "version": ruleset.version if ruleset else None,
                    "effective_from": ruleset.effective_from.isoformat() if ruleset else None,
                    "resources": [{"code": r.code, "name": r.name} for r in GameResource.query.filter_by(is_active=True).order_by(GameResource.sort_order).all()],
                    "habits": [{"id": h.id, "name": h.name, "active": h.is_active} for h in habits],
                    "youtube_tags": tags,
                    "rules": [{
                        "source_type": r.source_type, "source_key": r.source_key,
                        "resource_code": r.resource.code, "amount": r.amount,
                        "calculation": r.calculation, "unit_size": r.unit_size,
                        "enabled": r.enabled,
                    } for r in rules],
                })

            payload = request.get_json(silent=True) or {}
            entries = payload.get("rules")
            if not isinstance(entries, list):
                return error("rulesは配列で指定してください。", 400)
            current = GameRewardRuleSet.query.order_by(GameRewardRuleSet.version.desc()).first()
            next_version = (current.version if current else 0) + 1
            effective_from = _today_jst() + timedelta(days=1)
            new_set = GameRewardRuleSet(version=next_version, effective_from=effective_from)
            db.session.add(new_set)
            db.session.flush()
            for item in entries:
                if not isinstance(item, dict):
                    raise ValueError("報酬ルールの形式が正しくありません。")
                source_type = item.get("source_type")
                source_key = str(item.get("source_key", "")).strip()
                resource_code = item.get("resource_code")
                amount = item.get("amount")
                calculation = item.get("calculation", "fixed")
                unit_size = item.get("unit_size", 1)
                if source_type not in ("youtube_tag", "habit") or not source_key:
                    raise ValueError("報酬対象の種類または識別子が不正です。")
                if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
                    raise ValueError("獲得量は0以上の整数にしてください。")
                if calculation not in ("fixed", "per_unit") or isinstance(unit_size, bool) or not isinstance(unit_size, int) or unit_size < 1:
                    raise ValueError("報酬計算方式または単位が不正です。")
                resource = GameResource.query.filter_by(code=resource_code, is_active=True).first()
                if resource is None:
                    raise ValueError(f"資源が見つかりません: {resource_code}")
                db.session.add(GameRewardRule(
                    rule_set_id=new_set.id, source_type=source_type,
                    source_key=source_key, resource_id=resource.id,
                    amount=amount, calculation=calculation, unit_size=unit_size,
                    enabled=item.get("enabled", True) is True,
                ))
            db.session.commit()
            return success({"version": new_set.version, "effective_from": effective_from.isoformat()}, "報酬設定を保存しました。新設定は翌日から有効です。")
        except (TypeError, ValueError) as exc:
            db.session.rollback()
            return error(str(exc), 400)
        except Exception as exc:
            db.session.rollback()
            return error(f"報酬設定の保存に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/collect", methods=["POST"])
    def collect_game_rewards():
        try:
            player = _ensure_game()
            habit_count = _collect_habits(player)
            youtube_count = _collect_youtube(player)
            db.session.commit()
            return success({
                "processed_habit_records": habit_count,
                "processed_youtube_view_units": youtube_count,
                "resources": [{
                    "code": row.resource.code, "name": row.resource.name, "amount": row.amount,
                } for row in GamePlayerResource.query.filter_by(player_id=player.id).all()],
            }, "活動記録の報酬を反映しました。")
        except Exception as exc:
            db.session.rollback()
            return error(f"報酬の反映に失敗しました: {exc}", 500)
