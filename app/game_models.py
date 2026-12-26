"""MyProgress World game persistence models.

All game data is isolated from existing activity tables.
"""
from datetime import datetime
from app.models import db, JST


class GamePlayer(db.Model):
    __tablename__ = "game_players"
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))


class GameResource(db.Model):
    __tablename__ = "game_resources"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.Text)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class GamePlayerResource(db.Model):
    __tablename__ = "game_player_resources"
    __table_args__ = (db.UniqueConstraint("player_id", "resource_id", name="uq_game_player_resource"),)
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False, index=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST), onupdate=lambda: datetime.now(JST))
    resource = db.relationship("GameResource")


class GameRewardRuleSet(db.Model):
    __tablename__ = "game_reward_rule_sets"
    id = db.Column(db.Integer, primary_key=True)
    version = db.Column(db.Integer, nullable=False, unique=True)
    effective_from = db.Column(db.Date, nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    rules = db.relationship("GameRewardRule", backref="rule_set", cascade="all, delete-orphan")


class GameRewardRule(db.Model):
    __tablename__ = "game_reward_rules"
    __table_args__ = (
        db.UniqueConstraint("rule_set_id", "source_type", "source_key", "resource_id", name="uq_game_reward_rule"),
        db.CheckConstraint("source_type IN ('youtube_tag', 'habit')", name="ck_game_reward_source_type"),
        db.CheckConstraint("calculation IN ('fixed', 'per_unit')", name="ck_game_reward_calculation"),
    )
    id = db.Column(db.Integer, primary_key=True)
    rule_set_id = db.Column(db.Integer, db.ForeignKey("game_reward_rule_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    source_type = db.Column(db.String(20), nullable=False)
    source_key = db.Column(db.String(255), nullable=False)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    calculation = db.Column(db.String(20), nullable=False, default="fixed")
    unit_size = db.Column(db.Integer, nullable=False, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    resource = db.relationship("GameResource")


class GameRewardEvent(db.Model):
    __tablename__ = "game_reward_events"
    __table_args__ = (
        db.UniqueConstraint("player_id", "source_type", "source_key", name="uq_game_reward_source"),
    )
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False)
    source_type = db.Column(db.String(20), nullable=False)
    source_key = db.Column(db.String(255), nullable=False)
    activity_date = db.Column(db.Date, nullable=False, index=True)
    rule_set_id = db.Column(db.Integer, db.ForeignKey("game_reward_rule_sets.id"), nullable=True)
    processed_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    items = db.relationship("GameRewardEventItem", backref="event", cascade="all, delete-orphan")


class GameRewardEventItem(db.Model):
    __tablename__ = "game_reward_event_items"
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("game_reward_events.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    resource = db.relationship("GameResource")


class GameResourceTransaction(db.Model):
    __tablename__ = "game_resource_transactions"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False, index=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    transaction_type = db.Column(db.String(30), nullable=False)
    reference_key = db.Column(db.String(255), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))


class GameBonusRule(db.Model):
    __tablename__ = "game_bonus_rules"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(60), nullable=False, unique=True)
    name = db.Column(db.String(100), nullable=False)
    bonus_type = db.Column(db.String(10), nullable=False)
    condition_config = db.Column(db.Text, nullable=False, default="{}")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class GameBonusClaim(db.Model):
    __tablename__ = "game_bonus_claims"
    __table_args__ = (db.UniqueConstraint("player_id", "bonus_code", "period_start", name="uq_game_bonus_claim"),)
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False)
    bonus_code = db.Column(db.String(60), nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))


class GamePlot(db.Model):
    __tablename__ = "game_plots"
    __table_args__ = (
        db.UniqueConstraint("player_id", "plot_code", name="uq_game_player_plot"),
        db.UniqueConstraint("player_id", "grid_x", "grid_y", name="uq_game_plot_position"),
    )
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False)
    plot_code = db.Column(db.String(40), nullable=False)
    grid_x = db.Column(db.Integer, nullable=False)
    grid_y = db.Column(db.Integer, nullable=False)
    is_unlocked = db.Column(db.Boolean, nullable=False, default=False)
    unlocked_at = db.Column(db.DateTime)


class GameBuilding(db.Model):
    __tablename__ = "game_buildings"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(60), nullable=False, unique=True)
    name = db.Column(db.String(100), nullable=False)
    category = db.Column(db.String(40), nullable=False, default="residential")
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class GameBuildingCost(db.Model):
    __tablename__ = "game_building_costs"
    __table_args__ = (db.UniqueConstraint("building_id", "level", "resource_id", name="uq_game_building_cost"),)
    id = db.Column(db.Integer, primary_key=True)
    building_id = db.Column(db.Integer, db.ForeignKey("game_buildings.id"), nullable=False)
    level = db.Column(db.Integer, nullable=False, default=1)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)


class GamePlacedBuilding(db.Model):
    __tablename__ = "game_placed_buildings"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False, index=True)
    building_id = db.Column(db.Integer, db.ForeignKey("game_buildings.id"), nullable=False)
    plot_id = db.Column(db.Integer, db.ForeignKey("game_plots.id"), nullable=False)
    grid_x = db.Column(db.Integer, nullable=False)
    grid_y = db.Column(db.Integer, nullable=False)
    rotation = db.Column(db.Integer, nullable=False, default=0)
    level = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    building = db.relationship("GameBuilding")


class GameSetting(db.Model):
    __tablename__ = "game_settings"
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST), onupdate=lambda: datetime.now(JST))
