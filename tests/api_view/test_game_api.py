import sqlite3

from sqlalchemy import inspect

from app import create_app
from app.game_models import (
    GamePlacedBuilding,
    GameResourceTransaction,
)
from app.models import db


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
