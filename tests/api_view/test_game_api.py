import sqlite3
from datetime import datetime

from sqlalchemy import inspect

from app import create_app
from app.game_models import (
    GamePlacedBuilding,
    GamePlayer,
    GameResourceTransaction,
    GameRewardEvent,
    GameRewardRuleSet,
)
from app.models import db, Habit, HabitRecord, JST, Comment


def test_game_build_records_timestamp_and_resource_ledger(client, app):
    state_response = client.get("/api/my-progress/game")
    assert state_response.status_code == 200
    state = state_response.get_json()["data"]
    center_plot = next(plot for plot in state["plots"] if plot["x"] == 2 and plot["y"] == 2)

    for code, amount in (("wood", 100), ("stone", 100)):
        response = client.post(
            "/api/my-progress/game/debug/resources",
            json={"resource_code": code, "amount": amount},
        )
        assert response.status_code == 200

    response = client.post(
        "/api/my-progress/game/build",
        json={"building_code": "house", "plot_id": center_plot["id"]},
    )
    assert response.status_code == 200

    with app.app_context():
        placed = GamePlacedBuilding.query.one()
        assert placed.created_at is not None
        costs = GameResourceTransaction.query.filter_by(
            transaction_type="building_cost"
        ).order_by(GameResourceTransaction.amount).all()
        assert len(costs) == 2
        assert sorted(item.amount for item in costs) == [-10, -5]
        grants = GameResourceTransaction.query.filter_by(
            transaction_type="debug_grant"
        ).all()
        assert len(grants) == 2
        assert all(item.amount == 100 for item in grants)


def test_legacy_placed_buildings_table_gets_created_at_migration(tmp_path):
    database_path = tmp_path / "legacy-game.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE game_placed_buildings (
                id INTEGER PRIMARY KEY,
                player_id INTEGER NOT NULL,
                building_id INTEGER NOT NULL,
                plot_id INTEGER NOT NULL UNIQUE,
                grid_x INTEGER NOT NULL,
                grid_y INTEGER NOT NULL,
                level INTEGER NOT NULL DEFAULT 1,
                rotation INTEGER NOT NULL DEFAULT 0
            )
            """
        )

    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
    })

    with app.app_context():
        columns = {column["name"] for column in inspect(db.engine).get_columns("game_placed_buildings")}
        assert "created_at" in columns
        column = next(item for item in inspect(db.engine).get_columns("game_placed_buildings") if item["name"] == "created_at")
        assert column["nullable"] is False
        db.session.remove()
        db.drop_all()


def test_land_expansion_requires_adjacent_plot_and_records_cost(client, app):
    state = client.get("/api/my-progress/game").get_json()["data"]
    center = next(plot for plot in state["plots"] if plot["x"] == 2 and plot["y"] == 2)
    adjacent = next(plot for plot in state["plots"] if plot["x"] == 2 and plot["y"] == 1)
    distant = next(plot for plot in state["plots"] if plot["x"] == 0 and plot["y"] == 0)

    denied = client.post("/api/my-progress/game/expand", json={"plot_id": distant["id"]})
    assert denied.status_code == 400

    for code, amount in (("wood", 20), ("stone", 10)):
        assert client.post(
            "/api/my-progress/game/debug/resources",
            json={"resource_code": code, "amount": amount},
        ).status_code == 200

    expanded = client.post("/api/my-progress/game/expand", json={"plot_id": adjacent["id"]})
    assert expanded.status_code == 200

    refreshed = client.get("/api/my-progress/game").get_json()["data"]
    assert next(plot for plot in refreshed["plots"] if plot["id"] == adjacent["id"])["unlocked"] is True

    with app.app_context():
        transactions = GameResourceTransaction.query.filter_by(transaction_type="land_expansion").all()
        assert sorted(item.amount for item in transactions) == [-20, -10]


def test_building_upgrade_consumes_resources_and_caps_at_level_five(client, app):
    state = client.get("/api/my-progress/game").get_json()["data"]
    center = next(plot for plot in state["plots"] if plot["x"] == 2 and plot["y"] == 2)

    for code, amount in (("wood", 100), ("stone", 100), ("knowledge", 100)):
        assert client.post(
            "/api/my-progress/game/debug/resources",
            json={"resource_code": code, "amount": amount},
        ).status_code == 200

    built = client.post(
        "/api/my-progress/game/build",
        json={"building_code": "house", "plot_id": center["id"]},
    )
    assert built.status_code == 200
    placed_id = built.get_json()["data"]["placed_building_id"]

    upgraded = client.post(
        "/api/my-progress/game/upgrade",
        json={"placed_building_id": placed_id},
    )
    assert upgraded.status_code == 200
    assert upgraded.get_json()["data"]["level"] == 2

    with app.app_context():
        placed = GamePlacedBuilding.query.get(placed_id)
        assert placed.level == 2
        transactions = GameResourceTransaction.query.filter_by(transaction_type="building_upgrade").all()
        assert sorted(item.amount for item in transactions) == [-15, -8, -3]


def test_building_production_is_applied_once_per_day_and_scales_with_level(client, app):
    state = client.get("/api/my-progress/game").get_json()["data"]
    center = next(plot for plot in state["plots"] if plot["x"] == 2 and plot["y"] == 2)
    for code, amount in (("wood", 100), ("stone", 100), ("knowledge", 100)):
        assert client.post(
            "/api/my-progress/game/debug/resources",
            json={"resource_code": code, "amount": amount},
        ).status_code == 200

    built = client.post(
        "/api/my-progress/game/build",
        json={"building_code": "farm", "plot_id": center["id"]},
    )
    assert built.status_code == 200
    placed_id = built.get_json()["data"]["placed_building_id"]
    assert client.post(
        "/api/my-progress/game/upgrade",
        json={"placed_building_id": placed_id},
    ).status_code == 200

    first = client.post("/api/my-progress/game/collect")
    assert first.status_code == 200
    assert first.get_json()["data"]["produced_buildings"] == 1
    second = client.post("/api/my-progress/game/collect")
    assert second.status_code == 200
    assert second.get_json()["data"]["produced_buildings"] == 0

    with app.app_context():
        food = GameResourceTransaction.query.filter_by(
            transaction_type="building_production"
        ).all()
        assert len(food) == 1
        assert food[0].amount == 4



def test_activity_records_grant_experience_and_level_up_only_once(client, app):
    with app.app_context():
        habit = Habit(name="経験値テスト")
        db.session.add(habit)
        db.session.flush()
        today = datetime.now(JST).date()
        for _ in range(11):
            db.session.add(HabitRecord(
                habit_id=habit.id,
                record_date=today,
                duration_minutes=5,
                record_type="duration",
            ))
        db.session.commit()

    first = client.post("/api/my-progress/game/collect")
    assert first.status_code == 200
    result = first.get_json()["data"]
    assert result["processed_habit_records"] == 11
    assert result["xp_gained"] == 110
    assert result["level_ups"] == 1
    assert result["player"]["level"] == 2
    assert result["player"]["experience"] == 10
    assert result["player"]["xp_to_next_level"] == 200

    second = client.post("/api/my-progress/game/collect")
    assert second.status_code == 200
    repeated = second.get_json()["data"]
    assert repeated["processed_habit_records"] == 0
    assert repeated["xp_gained"] == 0
    assert repeated["level_ups"] == 0
    assert repeated["player"]["level"] == 2
    assert repeated["player"]["experience"] == 10


def test_watched_youtube_channel_tags_grant_configured_rewards_once(
    client, app, monkeypatch
):
    state = client.get("/api/my-progress/game").get_json()["data"]
    today = datetime.now(JST).date()

    saved = client.put(
        "/api/my-progress/game/reward-settings",
        json={"rules": [
            {
                "source_type": "youtube_tag",
                "source_key": "study",
                "resource_code": "wood",
                "amount": 2,
                "calculation": "fixed",
                "unit_size": 1,
                "enabled": True,
            },
            {
                "source_type": "youtube_tag",
                "source_key": "science",
                "resource_code": "knowledge",
                "amount": 3,
                "calculation": "fixed",
                "unit_size": 1,
                "enabled": True,
            },
        ]},
    )
    assert saved.status_code == 200

    with app.app_context():
        ruleset = GameRewardRuleSet.query.order_by(
            GameRewardRuleSet.version.desc()
        ).first()
        ruleset.effective_from = today
        db.session.add(Comment(
            video_id="abcdefghijk",
            media_type="youtube",
            content=f"視聴日: {today.isoformat()}",
        ))
        db.session.commit()

    class FakeYouTubeDB:
        def __init__(self):
            pass

        def get_video_details_by_id(self, video_id):
            assert video_id == "abcdefghijk"
            return {"video_id": video_id, "channel_id": "UC-test-channel"}

        def get_channel_tags(self, channel_id):
            assert channel_id == "UC-test-channel"
            return ["study", "science", "not-configured"]

        def list_tags(self):
            return ["study", "science", "not-configured"]

    monkeypatch.setattr(
        "myutils.youtube_api.youtube_db.YouTubeDB",
        FakeYouTubeDB,
    )

    settings = client.get("/api/my-progress/game/reward-settings")
    assert settings.status_code == 200
    assert settings.get_json()["data"]["youtube_tags"] == [
        "study", "science", "not-configured"
    ]

    first = client.post("/api/my-progress/game/collect")
    assert first.status_code == 200
    result = first.get_json()["data"]
    assert result["processed_youtube_tag_events"] == 2
    assert result["xp_gained"] == 10

    resources = {item["code"]: item["amount"] for item in result["resources"]}
    assert resources["wood"] == 2
    assert resources["knowledge"] == 3

    second = client.post("/api/my-progress/game/collect")
    assert second.status_code == 200
    repeated = second.get_json()["data"]
    assert repeated["processed_youtube_tag_events"] == 0
    assert repeated["xp_gained"] == 0

    with app.app_context():
        events = GameRewardEvent.query.filter_by(
            source_type="youtube_tag"
        ).all()
        assert len(events) == 2


def test_level_gated_building_unlocks_and_produces_resources(client, app):
    state = client.get("/api/my-progress/game").get_json()["data"]
    workshop = next(item for item in state["buildings"] if item["code"] == "workshop")
    assert workshop["required_level"] == 2
    assert workshop["unlocked"] is False
    center = next(plot for plot in state["plots"] if plot["x"] == 2 and plot["y"] == 2)

    for code, amount in (("wood", 100), ("stone", 100), ("knowledge", 100)):
        assert client.post(
            "/api/my-progress/game/debug/resources",
            json={"resource_code": code, "amount": amount},
        ).status_code == 200

    locked = client.post(
        "/api/my-progress/game/build",
        json={"building_code": "workshop", "plot_id": center["id"]},
    )
    assert locked.status_code == 400
    assert "主人公Lv.2" in locked.get_json()["error"]

    with app.app_context():
        player = GamePlayer.query.one()
        player.level = 2
        db.session.commit()

    refreshed = client.get("/api/my-progress/game").get_json()["data"]
    workshop = next(item for item in refreshed["buildings"] if item["code"] == "workshop")
    assert workshop["unlocked"] is True

    built = client.post(
        "/api/my-progress/game/build",
        json={"building_code": "workshop", "plot_id": center["id"]},
    )
    assert built.status_code == 200

    collected = client.post("/api/my-progress/game/collect")
    assert collected.status_code == 200
    resources = {
        item["code"]: item["amount"]
        for item in collected.get_json()["data"]["resources"]
    }
    assert resources["wood"] == 81


def test_youtube_tag_reward_rejects_per_unit_calculation(client):
    response = client.put(
        "/api/my-progress/game/reward-settings",
        json={"rules": [{
            "source_type": "youtube_tag",
            "source_key": "study",
            "resource_code": "wood",
            "amount": 2,
            "calculation": "per_unit",
            "unit_size": 5,
            "enabled": True,
        }]},
    )
    assert response.status_code == 400
    assert "固定報酬のみ" in response.get_json()["error"]
