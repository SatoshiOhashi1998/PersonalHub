"""API for the MyProgress activity-driven town game."""
from datetime import date, datetime, timedelta
import hashlib
import json
from uuid import uuid4
from flask import current_app, request
from sqlalchemy import and_, or_
from app.models import db, JST, Habit, HabitRecord, Comment
from app.game_models import (GamePlayer, GameResource, GamePlayerResource, GameRewardRuleSet,
    GameRewardRule, GameRewardEvent, GameRewardEventItem, GameResourceTransaction,
    GamePlot, GameBuilding, GamePlacedBuilding)
from app.utils.api_response import success, error

BUILD_COSTS = {
    "house": {"wood": 10, "stone": 5},
    "farm": {"wood": 8, "stone": 2},
    "library": {"wood": 12, "stone": 8, "knowledge": 5},
    "workshop": {"wood": 20, "stone": 15, "knowledge": 3},
    "market": {"wood": 25, "stone": 10, "knowledge": 10},
    "observatory": {"wood": 40, "stone": 30, "knowledge": 25},
}

BUILDING_REQUIRED_LEVELS = {
    "house": 1,
    "farm": 1,
    "library": 1,
    "workshop": 2,
    "market": 3,
    "observatory": 5,
}

XP_PER_HABIT_RECORD = 10
XP_PER_YOUTUBE_TAG_EVENT = 5

RESOURCE_DEFS = [
    ("wood", "木材", "建物の建設・強化", 10),
    ("stone", "石材", "道路や施設の建設", 20),
    ("food", "食料", "街の発展", 30),
    ("knowledge", "知識", "研究・解放", 40),
    ("coin", "コイン", "購入・装飾", 50),
]
def _today():
    return datetime.now(JST).date()

def _init_game():
    player = GamePlayer.query.order_by(GamePlayer.id).first()
    if player is None:
        player = GamePlayer()
        db.session.add(player)
        db.session.flush()
    for code, name, desc, order in RESOURCE_DEFS:
        resource = GameResource.query.filter_by(code=code).first()
        if resource is None:
            resource = GameResource(code=code, name=name, description=desc, sort_order=order)
            db.session.add(resource)
            db.session.flush()
        if not GamePlayerResource.query.filter_by(player_id=player.id, resource_id=resource.id).first():
            db.session.add(GamePlayerResource(player_id=player.id, resource_id=resource.id, amount=0))
    if not GameRewardRuleSet.query.first():
        db.session.add(GameRewardRuleSet(version=1, effective_from=_today()))
    if not GamePlot.query.filter_by(player_id=player.id).first():
        for y in range(5):
            for x in range(5):
                db.session.add(GamePlot(player_id=player.id, plot_code=f"{x}:{y}", grid_x=x, grid_y=y, is_unlocked=(x == 2 and y == 2)))
    for code, name, category, desc in [
        ("house", "住宅", "residential", "街の住人が暮らす建物"),
        ("farm", "農場", "production", "食料を生み出す施設"),
        ("library", "図書館", "culture", "知識を象徴する施設"),
        ("workshop", "工房", "production", "木材を加工し、街のものづくりを支える施設"),
        ("market", "市場", "commerce", "商人が集まり、コインを生み出す施設"),
        ("observatory", "天文台", "research", "星を観測し、知識を生み出す研究施設"),
    ]:
        if not GameBuilding.query.filter_by(code=code).first():
            db.session.add(GameBuilding(code=code, name=name, category=category, description=desc))
    db.session.commit()
    return player

def _rule_set(activity_date):
    # 活動日以前に有効化された最新のルールセットを適用する。
    return GameRewardRuleSet.query.filter(GameRewardRuleSet.effective_from <= activity_date).order_by(GameRewardRuleSet.version.desc()).first()

def _apply(player, source_type, source_key, activity_date, source_keys, value):
    ruleset = _rule_set(activity_date)
    if ruleset is None:
        return False
    existing = GameRewardEvent.query.filter_by(player_id=player.id, source_type=source_type, source_key=source_key).first()
    if existing:
        return False
    event = GameRewardEvent(player_id=player.id, source_type=source_type, source_key=source_key, activity_date=activity_date, rule_set_id=ruleset.id, processed_at=datetime.now(JST))
    db.session.add(event)
    db.session.flush()
    rules = GameRewardRule.query.filter_by(rule_set_id=ruleset.id, source_type=source_type, enabled=True).filter(GameRewardRule.source_key.in_(source_keys)).all() if source_keys else []
    totals = {}
    for rule in rules:
        amount = rule.amount if rule.calculation == "fixed" else rule.amount * (value // max(1, rule.unit_size))
        if amount > 0:
            totals[rule.resource_id] = totals.get(rule.resource_id, 0) + amount
    for resource_id, amount in totals.items():
        db.session.add(GameRewardEventItem(event_id=event.id, resource_id=resource_id, amount=amount))
        balance = GamePlayerResource.query.filter_by(player_id=player.id, resource_id=resource_id).with_for_update().first()
        balance.amount += amount
        db.session.add(GameResourceTransaction(player_id=player.id, resource_id=resource_id, amount=amount, transaction_type="activity_reward", reference_key=f"event:{event.id}:{resource_id}"))
    return True


def _collect_youtube_tag_rewards(player):
    """視聴日コメントとチャンネルタグを照合してYouTube報酬を処理する。"""
    has_rules = GameRewardRule.query.filter_by(
        source_type="youtube_tag", enabled=True
    ).first()
    if has_rules is None:
        return 0, None

    try:
        from myutils.youtube_api.youtube_db import YouTubeDB
        cache_db = YouTubeDB()
    except Exception as exc:
        return 0, f"YouTubeキャッシュを利用できません: {exc}"

    comments = Comment.query.filter_by(media_type="youtube").filter(
        Comment.content.like("視聴日:%")
    ).order_by(Comment.id).all()
    processed = 0
    video_cache = {}
    channel_tag_cache = {}
    ruleset_tag_cache = {}

    for comment in comments:
        try:
            activity_date = date.fromisoformat(
                comment.content.partition(":")[2].strip()
            )
        except (TypeError, ValueError):
            continue

        ruleset = _rule_set(activity_date)
        if ruleset is None:
            continue
        if ruleset.id not in ruleset_tag_cache:
            ruleset_tag_cache[ruleset.id] = {
                row[0] for row in db.session.query(GameRewardRule.source_key).filter_by(
                    rule_set_id=ruleset.id,
                    source_type="youtube_tag",
                    enabled=True,
                ).distinct().all()
            }
        enabled_tags = ruleset_tag_cache[ruleset.id]
        if not enabled_tags:
            continue

        if comment.video_id not in video_cache:
            try:
                video_cache[comment.video_id] = cache_db.get_video_details_by_id(
                    comment.video_id
                )
            except Exception:
                video_cache[comment.video_id] = None
        video = video_cache[comment.video_id]
        if not video or not video.get("channel_id"):
            continue

        channel_id = video["channel_id"]
        if channel_id not in channel_tag_cache:
            try:
                channel_tag_cache[channel_id] = cache_db.get_channel_tags(channel_id)
            except Exception:
                channel_tag_cache[channel_id] = []
        tags = channel_tag_cache[channel_id]
        if not isinstance(tags, list):
            continue

        for tag in sorted({
            value.strip() for value in tags
            if isinstance(value, str) and value.strip() in enabled_tags
        }):
            identity = json.dumps([comment.video_id, activity_date.isoformat(), tag], ensure_ascii=False, separators=(",", ":"))
            source_key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            if _apply(
                player,
                "youtube_tag",
                source_key,
                activity_date,
                [tag],
                1,
            ):
                processed += 1

    return processed, None

def _is_adjacent_to_unlocked(player_id, plot):
    return GamePlot.query.filter_by(player_id=player_id, is_unlocked=True).filter(
        or_(
            and_(GamePlot.grid_x == plot.grid_x - 1, GamePlot.grid_y == plot.grid_y),
            and_(GamePlot.grid_x == plot.grid_x + 1, GamePlot.grid_y == plot.grid_y),
            and_(GamePlot.grid_x == plot.grid_x, GamePlot.grid_y == plot.grid_y - 1),
            and_(GamePlot.grid_x == plot.grid_x, GamePlot.grid_y == plot.grid_y + 1),
        )
    ).first() is not None


def _land_cost(unlocked_count):
    # 初期区画を除いた開拓回数に応じて段階的に費用を増やす。
    expansion_index = max(0, unlocked_count - 1)
    return {"wood": 20 + expansion_index * 10, "stone": 10 + expansion_index * 5}


def _upgrade_cost(level):
    # levelは現在の建物レベル。最大Lv.5。
    return {"wood": 15 * level, "stone": 8 * level, "knowledge": 3 * level}


def _charge_resources(player, costs, transaction_type, reference_prefix):
    balances = {
        balance.resource.code: balance
        for balance in GamePlayerResource.query.filter_by(player_id=player.id).all()
    }
    if any(code not in balances or balances[code].amount < amount for code, amount in costs.items()):
        return False
    resources = {resource.code: resource for resource in GameResource.query.filter(
        GameResource.code.in_(list(costs))
    ).all()}
    for code, amount in costs.items():
        balance = balances[code]
        balance.amount -= amount
        db.session.add(GameResourceTransaction(
            player_id=player.id,
            resource_id=resources[code].id,
            amount=-amount,
            transaction_type=transaction_type,
            reference_key=f"{reference_prefix}:{resources[code].id}",
        ))
    return True


def register_game_routes(api_bp):
    @api_bp.route("/api/my-progress/game", methods=["GET"])
    def game_state():
        try:
            player = _init_game()
            resources = [{"code": b.resource.code, "name": b.resource.name, "amount": b.amount} for b in GamePlayerResource.query.filter_by(player_id=player.id).all()]
            all_plots = GamePlot.query.filter_by(player_id=player.id).order_by(GamePlot.grid_y, GamePlot.grid_x).all()
            unlocked_coords = {(plot.grid_x, plot.grid_y) for plot in all_plots if plot.is_unlocked}
            unlocked_count = len(unlocked_coords)
            land_cost = _land_cost(unlocked_count)
            plots = []
            for plot in all_plots:
                adjacent = any(
                    (plot.grid_x + dx, plot.grid_y + dy) in unlocked_coords
                    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))
                )
                can_unlock = not plot.is_unlocked and adjacent
                plots.append({"id": plot.id, "x": plot.grid_x, "y": plot.grid_y,
                    "unlocked": plot.is_unlocked, "can_unlock": can_unlock,
                    "unlock_cost": land_cost if can_unlock else None})
            production = {
                "house": {"resource_code": "coin", "amount_per_level": 1},
                "farm": {"resource_code": "food", "amount_per_level": 2},
                "library": {"resource_code": "knowledge", "amount_per_level": 1},
                "workshop": {"resource_code": "wood", "amount_per_level": 1},
                "market": {"resource_code": "coin", "amount_per_level": 2},
                "observatory": {"resource_code": "knowledge", "amount_per_level": 2},
            }
            buildings = [{
                "id": b.id, "code": b.code, "name": b.name, "category": b.category,
                "description": b.description, "cost": BUILD_COSTS.get(b.code, {}),
                "required_level": BUILDING_REQUIRED_LEVELS.get(b.code, 1),
                "unlocked": player.level >= BUILDING_REQUIRED_LEVELS.get(b.code, 1),
                "production": production.get(b.code),
            } for b in GameBuilding.query.filter_by(is_active=True).all()]
            placed = [{"id": b.id, "building_id": b.building_id, "code": b.building.code, "plot_id": b.plot_id,
                "x": b.grid_x, "y": b.grid_y, "level": b.level, "max_level": 5,
                "upgrade_cost": _upgrade_cost(b.level) if b.level < 5 else None}
                for b in GamePlacedBuilding.query.filter_by(player_id=player.id).all()]
            transaction_rows = db.session.query(
                GameResourceTransaction, GameResource
            ).join(
                GameResource, GameResource.id == GameResourceTransaction.resource_id
            ).filter(
                GameResourceTransaction.player_id == player.id
            ).order_by(
                GameResourceTransaction.created_at.desc(),
                GameResourceTransaction.id.desc(),
            ).limit(20).all()
            transactions = [{
                "id": transaction.id,
                "resource_code": resource.code,
                "resource_name": resource.name,
                "amount": transaction.amount,
                "transaction_type": transaction.transaction_type,
                "created_at": transaction.created_at.isoformat() if transaction.created_at else None,
            } for transaction, resource in transaction_rows]
            placed_codes = {building["code"] for building in placed}
            milestones = [
                {
                    "code": "first_growth", "name": "はじめての成長",
                    "description": "主人公をLv.2にする",
                    "progress": min(player.level, 2), "target": 2,
                    "unlocked": player.level >= 2,
                },
                {
                    "code": "land_expansion", "name": "街の拡張",
                    "description": "5区画を開拓する",
                    "progress": min(unlocked_count, 5), "target": 5,
                    "unlocked": unlocked_count >= 5,
                },
                {
                    "code": "builder", "name": "街の建築家",
                    "description": "建物を3棟建設する",
                    "progress": min(len(placed), 3), "target": 3,
                    "unlocked": len(placed) >= 3,
                },
                {
                    "code": "market", "name": "商業の発展",
                    "description": "市場を建設する（主人公Lv.3で解放）",
                    "progress": 1 if "market" in placed_codes else 0, "target": 1,
                    "unlocked": "market" in placed_codes,
                },
                {
                    "code": "observatory", "name": "星空の研究者",
                    "description": "天文台を建設する（主人公Lv.5で解放）",
                    "progress": 1 if "observatory" in placed_codes else 0, "target": 1,
                    "unlocked": "observatory" in placed_codes,
                },
            ]
            return success({"player": {"id": player.id, "name": player.name, "level": player.level, "experience": player.experience, "xp_to_next_level": player.level * 100},
                "resources": resources, "plots": plots, "buildings": buildings,
                "placed_buildings": placed, "transactions": transactions, "milestones": milestones})
        except Exception as exc:
            db.session.rollback()
            return error(f"ゲームデータの取得に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/reward-settings", methods=["GET", "PUT"])
    def game_reward_settings():
        try:
            _init_game()
            if request.method == "GET":
                # 設定画面には適用済みの版ではなく、保存済みの最新バージョンを表示する。
                # 翌日以降に適用する最新の保存済み設定を表示する。
                ruleset = GameRewardRuleSet.query.order_by(
                    GameRewardRuleSet.version.desc()
                ).first()
                habits = Habit.query.order_by(Habit.name).all()
                try:
                    from myutils.youtube_api.youtube_db import YouTubeDB
                    youtube_tags = YouTubeDB().list_tags()
                except Exception:
                    youtube_tags = []
                return success({"version": ruleset.version if ruleset else 0,
                    "resources": [{"code": r.code, "name": r.name} for r in GameResource.query.filter_by(is_active=True).order_by(GameResource.sort_order).all()],
                    "habits": [{"id": h.id, "name": h.name, "active": h.is_active} for h in habits],
                    "youtube_tags": youtube_tags,
                    "rules": [{"source_type": r.source_type, "source_key": r.source_key, "resource_code": r.resource.code, "amount": r.amount, "calculation": r.calculation, "unit_size": r.unit_size, "enabled": r.enabled} for r in GameRewardRule.query.filter_by(rule_set_id=ruleset.id).all()] if ruleset else []})
            payload = request.get_json(silent=True) or {}
            entries = payload.get("rules")
            if not isinstance(entries, list):
                return error("rulesは配列で指定してください。", 400)
            current = GameRewardRuleSet.query.order_by(GameRewardRuleSet.version.desc()).first()
            effective = _today() + timedelta(days=1)
            new_set = GameRewardRuleSet(version=(current.version + 1 if current else 1), effective_from=effective)
            db.session.add(new_set)
            db.session.flush()
            for item in entries:
                if not isinstance(item, dict):
                    raise ValueError("ルール形式が不正です。")
                source_type, source_key = item.get("source_type"), str(item.get("source_key", "")).strip()
                resource = GameResource.query.filter_by(code=item.get("resource_code"), is_active=True).first()
                amount, calc, unit = item.get("amount"), item.get("calculation", "fixed"), item.get("unit_size", 1)
                if source_type not in ("habit", "youtube_tag") or not source_key or not resource:
                    raise ValueError("報酬対象または資源が不正です。")
                if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0 or calc not in ("fixed", "per_unit") or isinstance(unit, bool) or not isinstance(unit, int) or unit < 1:
                    raise ValueError("報酬量・計算方式・単位が不正です。")
                if source_type == "youtube_tag" and calc != "fixed":
                    raise ValueError("YouTubeタグ報酬は記録1件ごとの固定報酬のみ設定できます。")
                db.session.add(GameRewardRule(rule_set_id=new_set.id, source_type=source_type, source_key=source_key, resource_id=resource.id, amount=amount, calculation=calc, unit_size=unit, enabled=item.get("enabled") is True))
            db.session.commit()
            return success({"version": new_set.version, "effective_from": effective.isoformat()}, "報酬設定を保存しました。翌日以降の活動記録に適用されます。")
        except (TypeError, ValueError) as exc:
            db.session.rollback()
            return error(str(exc), 400)
        except Exception as exc:
            db.session.rollback()
            return error(f"報酬設定の取得・保存に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/collect", methods=["POST"])
    def game_collect():
        try:
            player = _init_game()
            processed = 0
            for record in HabitRecord.query.order_by(HabitRecord.id).all():
                value = record.count_value if record.record_type == "count" else record.duration_minutes
                value = value or 0
                if value > 0 and _apply(player, "habit", str(record.id), record.record_date, [str(record.habit_id)], value):
                    processed += 1
            youtube_processed, youtube_warning = _collect_youtube_tag_rewards(player)
            # 新しく処理した活動だけに経験値を付与する。再実行時の二重付与を防ぐ。
            xp_gained = (
                processed * XP_PER_HABIT_RECORD
                + youtube_processed * XP_PER_YOUTUBE_TAG_EVENT
            )
            player.experience += xp_gained
            level_ups = 0
            while player.experience >= player.level * 100:
                player.experience -= player.level * 100
                player.level += 1
                level_ups += 1
            # 建物は1日1回、レベルに応じた資源を生産する。
            production = {
                "house": ("coin", 1),
                "farm": ("food", 2),
                "library": ("knowledge", 1),
                "workshop": ("wood", 1),
                "market": ("coin", 2),
                "observatory": ("knowledge", 2),
            }
            produced_buildings = 0
            today_key = _today().isoformat()
            for placed in GamePlacedBuilding.query.filter_by(player_id=player.id).all():
                effect = production.get(placed.building.code)
                if not effect:
                    continue
                resource_code, base_amount = effect
                resource = GameResource.query.filter_by(code=resource_code, is_active=True).first()
                balance = GamePlayerResource.query.filter_by(
                    player_id=player.id, resource_id=resource.id
                ).first() if resource else None
                if resource is None or balance is None:
                    continue
                reference_key = f"building-production:{placed.id}:{today_key}"
                if GameResourceTransaction.query.filter_by(reference_key=reference_key).first():
                    continue
                amount = base_amount * placed.level
                balance.amount += amount
                db.session.add(GameResourceTransaction(
                    player_id=player.id,
                    resource_id=resource.id,
                    amount=amount,
                    transaction_type="building_production",
                    reference_key=reference_key,
                ))
                produced_buildings += 1
            db.session.commit()
            return success({"processed_habit_records": processed,
                "processed_youtube_tag_events": youtube_processed,
                "youtube_tag_warning": youtube_warning,
                "produced_buildings": produced_buildings,
                "xp_gained": xp_gained, "level_ups": level_ups,
                "player": {"level": player.level, "experience": player.experience,
                    "xp_to_next_level": player.level * 100},
                "resources": [{"code": b.resource.code, "name": b.resource.name, "amount": b.amount}
                    for b in GamePlayerResource.query.filter_by(player_id=player.id).all()]},
                "習慣記録の報酬と建物の生産を反映しました。")
        except Exception as exc:
            db.session.rollback()
            return error(f"報酬の反映に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/debug/resources", methods=["POST"])
    def game_debug_add_resources():
        """開発・テスト環境専用の資源追加API."""
        if not current_app.testing and not current_app.config.get("GAME_DEBUG_TOOLS", False):
            return error("デバッグ用APIは無効です。", 404)
        try:
            player = _init_game()
            payload = request.get_json(silent=True) or {}
            resource_code = payload.get("resource_code")
            amount = payload.get("amount")
            if not isinstance(resource_code, str):
                return error("資源を指定してください。", 400)
            if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1 or amount > 9007199254740991:
                return error("追加量は1以上の安全な整数で指定してください。", 400)
            resource = GameResource.query.filter_by(code=resource_code, is_active=True).first()
            if resource is None:
                return error("指定された資源が見つかりません。", 404)
            balance = GamePlayerResource.query.filter_by(player_id=player.id, resource_id=resource.id).with_for_update().first()
            if balance is None:
                balance = GamePlayerResource(player_id=player.id, resource_id=resource.id, amount=0)
                db.session.add(balance)
            balance.amount += amount
            db.session.add(GameResourceTransaction(
                player_id=player.id,
                resource_id=resource.id,
                amount=amount,
                transaction_type="debug_grant",
                reference_key=f"debug:{uuid4().hex}",
            ))
            db.session.commit()
            return success({"resource_code": resource.code, "amount_added": amount, "total": balance.amount}, f"デバッグ用に{resource.name}を{amount:,}追加しました。")
        except Exception as exc:
            db.session.rollback()
            return error(f"デバッグ用資源の追加に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/expand", methods=["POST"])
    def game_expand():
        try:
            player = _init_game()
            payload = request.get_json(silent=True) or {}
            plot_id = payload.get("plot_id")
            if isinstance(plot_id, bool) or not isinstance(plot_id, int):
                return error("開拓する区画を指定してください。", 400)
            plot = GamePlot.query.filter_by(id=plot_id, player_id=player.id).first()
            if plot is None or plot.is_unlocked:
                return error("この区画は開拓できません。", 400)
            if not _is_adjacent_to_unlocked(player.id, plot):
                return error("開拓済みの区画に隣接する土地だけ開拓できます。", 400)
            unlocked_count = GamePlot.query.filter_by(player_id=player.id, is_unlocked=True).count()
            cost = _land_cost(unlocked_count)
            if not _charge_resources(player, cost, "land_expansion", f"plot:{plot.id}:unlock"):
                return error("土地の開拓に必要な資源が足りません。", 400)
            plot.is_unlocked = True
            db.session.commit()
            return success({"plot_id": plot.id, "unlocked_count": unlocked_count + 1}, "新しい土地を開拓しました。")
        except Exception as exc:
            db.session.rollback()
            return error(f"土地の開拓に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/upgrade", methods=["POST"])
    def game_upgrade():
        try:
            player = _init_game()
            payload = request.get_json(silent=True) or {}
            placed_id = payload.get("placed_building_id")
            if isinstance(placed_id, bool) or not isinstance(placed_id, int):
                return error("強化する建物を指定してください。", 400)
            placed = GamePlacedBuilding.query.filter_by(id=placed_id, player_id=player.id).first()
            if placed is None:
                return error("建物が見つかりません。", 404)
            if placed.level >= 5:
                return error("この建物は最大レベルです。", 400)
            cost = _upgrade_cost(placed.level)
            if not _charge_resources(player, cost, "building_upgrade", f"building:{placed.id}:level:{placed.level + 1}"):
                return error("建物の強化に必要な資源が足りません。", 400)
            placed.level += 1
            db.session.commit()
            return success({"placed_building_id": placed.id, "level": placed.level}, f"{placed.building.name}をレベル{placed.level}に強化しました。")
        except Exception as exc:
            db.session.rollback()
            return error(f"建物の強化に失敗しました: {exc}", 500)

    @api_bp.route("/api/my-progress/game/build", methods=["POST"])
    def game_build():
        try:
            player = _init_game()
            payload = request.get_json(silent=True) or {}
            building = GameBuilding.query.filter_by(code=payload.get("building_code"), is_active=True).first()
            plot = GamePlot.query.filter_by(id=payload.get("plot_id"), player_id=player.id, is_unlocked=True).first()
            if not building or not plot or GamePlacedBuilding.query.filter_by(plot_id=plot.id).first():
                return error("建物または建設場所が不正です。", 400)
            required_level = BUILDING_REQUIRED_LEVELS.get(building.code, 1)
            if player.level < required_level:
                return error(f"{building.name}は主人公Lv.{required_level}で解放されます。", 400)
            cost = BUILD_COSTS.get(building.code, {})
            balances = {b.resource.code: b for b in GamePlayerResource.query.filter_by(player_id=player.id).all()}
            if any(balances.get(code) is None or balances[code].amount < amount for code, amount in cost.items()):
                return error("資源が足りません。活動記録から資源を集めてください。", 400)
            placed = GamePlacedBuilding(
                player_id=player.id,
                building_id=building.id,
                plot_id=plot.id,
                grid_x=plot.grid_x,
                grid_y=plot.grid_y,
                created_at=datetime.now(JST),
            )
            db.session.add(placed)
            db.session.flush()
            for code, amount in cost.items():
                resource = GameResource.query.filter_by(code=code, is_active=True).first()
                balances[code].amount -= amount
                db.session.add(GameResourceTransaction(
                    player_id=player.id,
                    resource_id=resource.id,
                    amount=-amount,
                    transaction_type="building_cost",
                    reference_key=f"building:{placed.id}:{resource.id}",
                ))
            db.session.commit()
            return success({"built": building.code, "placed_building_id": placed.id}, "建物を建設しました。")
        except Exception as exc:
            db.session.rollback()
            return error(f"建設に失敗しました: {exc}", 500)
