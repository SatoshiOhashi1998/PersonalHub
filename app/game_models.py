"""Activity-driven town game models."""
from datetime import datetime
from app.models import db, JST


class GamePlayer(db.Model):
    __tablename__ = "game_players"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, default="開拓者")
    level = db.Column(db.Integer, nullable=False, default=1)
    experience = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))


class GameResource(db.Model):
    __tablename__ = "game_resources"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class GamePlayerResource(db.Model):
    __tablename__ = "game_player_resources"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False, index=True)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False, default=0)
    resource = db.relationship("GameResource")
    __table_args__ = (db.UniqueConstraint("player_id", "resource_id"),)


class GameRewardRuleSet(db.Model):
    __tablename__ = "game_reward_rule_sets"
    id = db.Column(db.Integer, primary_key=True)
    version = db.Column(db.Integer, nullable=False, unique=True)
    effective_from = db.Column(db.Date, nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))


class GameRewardRule(db.Model):
    __tablename__ = "game_reward_rules"
    id = db.Column(db.Integer, primary_key=True)
    rule_set_id = db.Column(db.Integer, db.ForeignKey("game_reward_rule_sets.id"), nullable=False, index=True)
    source_type = db.Column(db.String(30), nullable=False)
    source_key = db.Column(db.String(255), nullable=False)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    calculation = db.Column(db.String(20), nullable=False, default="fixed")
    unit_size = db.Column(db.Integer, nullable=False, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    resource = db.relationship("GameResource")


class GameRewardEvent(db.Model):
    __tablename__ = "game_reward_events"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False)
    source_type = db.Column(db.String(30), nullable=False)
    source_key = db.Column(db.String(255), nullable=False)
    activity_date = db.Column(db.Date, nullable=False)
    rule_set_id = db.Column(db.Integer, db.ForeignKey("game_reward_rule_sets.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    processed_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    __table_args__ = (db.UniqueConstraint("player_id", "source_type", "source_key"),)


class GameRewardEventItem(db.Model):
    __tablename__ = "game_reward_event_items"
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("game_reward_events.id", ondelete="CASCADE"), nullable=False)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)


class GamePlot(db.Model):
    __tablename__ = "game_plots"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False, index=True)
    plot_code = db.Column(db.String(40), nullable=False)
    grid_x = db.Column(db.Integer, nullable=False)
    grid_y = db.Column(db.Integer, nullable=False)
    is_unlocked = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (db.UniqueConstraint("player_id", "plot_code"),)


class GameBuilding(db.Model):
    __tablename__ = "game_buildings"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False)
    category = db.Column(db.String(40), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class GamePlacedBuilding(db.Model):
    __tablename__ = "game_placed_buildings"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False, index=True)
    building_id = db.Column(db.Integer, db.ForeignKey("game_buildings.id"), nullable=False)
    plot_id = db.Column(db.Integer, db.ForeignKey("game_plots.id"), nullable=False, unique=True)
    grid_x = db.Column(db.Integer, nullable=False)
    grid_y = db.Column(db.Integer, nullable=False)
    level = db.Column(db.Integer, nullable=False, default=1)
    rotation = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    building = db.relationship("GameBuilding")


class GameResourceTransaction(db.Model):
    __tablename__ = "game_resource_transactions"
    id = db.Column(db.Integer, primary_key=True)
    player_id = db.Column(db.Integer, db.ForeignKey("game_players.id"), nullable=False)
    resource_id = db.Column(db.Integer, db.ForeignKey("game_resources.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    transaction_type = db.Column(db.String(40), nullable=False)
    reference_key = db.Column(db.String(255), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
