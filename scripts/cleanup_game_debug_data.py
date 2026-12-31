"""One-time cleanup for game debug grants and resource transaction history.

Run from the PersonalHub repository:
    python scripts/cleanup_game_debug_data.py          # preview only
    python scripts/cleanup_game_debug_data.py --apply   # apply changes

Debug-granted balances are deducted before the transaction ledger is cleared.
Reward events are intentionally retained so already-processed activities cannot
be rewarded a second time.
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Python executes scripts with the scripts/ directory as sys.path[0].
# Add the repository root so the local app package can be imported.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.game_models import GamePlayerResource, GameResourceTransaction
from app.models import db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply the cleanup (default is preview)")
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
        debug_rows = GameResourceTransaction.query.filter_by(
            transaction_type="debug_grant"
        ).all()
        debug_totals = {}
        for row in debug_rows:
            key = (row.player_id, row.resource_id)
            debug_totals[key] = debug_totals.get(key, 0) + row.amount

        print(f"Debug grant records: {len(debug_rows)}")
        print(f"All resource transaction records to clear: {GameResourceTransaction.query.count()}")
        for (player_id, resource_id), amount in sorted(debug_totals.items()):
            balance = GamePlayerResource.query.filter_by(
                player_id=player_id, resource_id=resource_id
            ).first()
            current = balance.amount if balance else 0
            print(
                f"player={player_id}, resource={resource_id}: "
                f"balance {current} -> {max(0, current - amount)} "
                f"(debug grants: {amount})"
            )

        if not args.apply:
            print("\nPreview only. Re-run with --apply to commit these changes.")
            return

        for (player_id, resource_id), amount in debug_totals.items():
            balance = GamePlayerResource.query.filter_by(
                player_id=player_id, resource_id=resource_id
            ).with_for_update().first()
            if balance:
                balance.amount = max(0, balance.amount - amount)

        deleted = GameResourceTransaction.query.delete(synchronize_session=False)
        db.session.commit()
        print(f"Cleanup complete. Cleared {deleted} resource transaction records.")
        print("Reward event deduplication records and the rest of the game state were preserved.")


if __name__ == "__main__":
    main()
