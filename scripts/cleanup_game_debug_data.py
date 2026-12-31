"""Reset game development/debug state while preserving reward settings and deduplication.

Run from the PersonalHub repository:
    python scripts/cleanup_game_debug_data.py          # preview only
    python scripts/cleanup_game_debug_data.py --apply   # apply changes

The cleanup resets all player resources, character progression, placed buildings,
and unlocked land to the initial state. Resource transaction history is cleared.
Reward rules and reward-event deduplication records are intentionally retained.
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Python executes scripts with the scripts/ directory as sys.path[0].
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.game_models import (
    GamePlayer,
    GamePlayerResource,
    GameResourceTransaction,
    GamePlot,
    GamePlacedBuilding,
)
from app.models import db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply the reset (default is preview)")
    args = parser.parse_args()

    database_path = os.getenv("DB_PATH")
    if not database_path:
        raise SystemExit("DB_PATH is not configured. Set it in the environment or .env file.")

    db_uri = "sqlite:///" + Path(database_path).resolve().as_posix()
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": db_uri,
    })

    with app.app_context():
        players = GamePlayer.query.order_by(GamePlayer.id).all()
        balances = GamePlayerResource.query.all()
        plots = GamePlot.query.all()
        placed_buildings = GamePlacedBuilding.query.all()
        transactions_count = GameResourceTransaction.query.count()

        print(f"Players to reset: {len(players)}")
        for player in players:
            print(
                f"player={player.id}: level {player.level} -> 1, "
                f"experience {player.experience} -> 0"
            )

        print(f"Resource balances to reset: {len(balances)}")
        for balance in balances:
            resource_name = balance.resource.name if balance.resource else str(balance.resource_id)
            print(f"player={balance.player_id}, {resource_name}: {balance.amount} -> 0")

        print(f"Placed buildings to delete: {len(placed_buildings)}")
        print(f"Land plots to reset: {len(plots)}")
        for plot in plots:
            target_unlocked = plot.grid_x == 2 and plot.grid_y == 2
            if plot.is_unlocked != target_unlocked:
                print(
                    f"player={plot.player_id}, plot={plot.plot_code}: "
                    f"unlocked {plot.is_unlocked} -> {target_unlocked}"
                )
        print(f"Resource transaction records to clear: {transactions_count}")

        if not args.apply:
            print("\nPreview only. Re-run with --apply to commit this reset.")
            return

        for balance in balances:
            balance.amount = 0

        for player in players:
            player.level = 1
            player.experience = 0

        GamePlacedBuilding.query.delete(synchronize_session=False)

        for plot in plots:
            plot.is_unlocked = plot.grid_x == 2 and plot.grid_y == 2

        deleted_transactions = GameResourceTransaction.query.delete(
            synchronize_session=False
        )
        db.session.commit()

        print("\nGame reset complete.")
        print(f"Cleared {deleted_transactions} resource transaction records.")
        print("Reward settings and reward-event deduplication records were preserved.")


if __name__ == "__main__":
    main()
