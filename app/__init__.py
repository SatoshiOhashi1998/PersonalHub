"""
Flaskアプリケーションモジュール
"""

import os
from datetime import timedelta
from sqlalchemy import event, inspect, text

from flask import Flask
from flask_cors import CORS

from app.log import setup_logging
from app.views.web import web
from app.views.api import api_bp
from app.scheduler import Scheduler
from app.models import db
from app.services.picshelf_db import init_picshelf_database
from app.services.picshelf_scanner import start_scan
from app.services.mahjong_db import init_mahjong_database
from app.services.shogi_db import init_shogi_database


def _configure_sqlite(app):
    """Configure SQLite connection behavior and enable WAL for file databases."""
    engine = db.engine
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def configure_connection(connection, _connection_record):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout = 30000")
            cursor.execute("PRAGMA foreign_keys = ON")
        finally:
            cursor.close()

    # WAL is persistent per database file. In-memory test databases cannot use WAL.
    database_path = engine.url.database
    if database_path and database_path != ":memory:":
        with engine.connect() as connection:
            mode = connection.exec_driver_sql("PRAGMA journal_mode = WAL").scalar()
        if str(mode).lower() != "wal":
            raise RuntimeError(
                f"SQLite WAL mode could not be enabled (current mode: {mode!r})."
            )
        app.logger.info("SQLite WAL mode enabled for the main database.")


def create_app(test_config=None):
    app = Flask(
        __name__,
        template_folder='templates',
        static_folder='static'
    )

    app.permanent_session_lifetime = timedelta(minutes=5)
    app.config['JSON_AS_ASCII'] = False

    if test_config:
        app.config.update(test_config)

    CORS(app)

    app.register_blueprint(web)
    app.register_blueprint(api_bp)

    setup_logging()

    # DB設定
    # テスト時はtest_configで指定されたDBを使用する。
    # 通常起動時のみ環境変数DB_PATHからDBを設定する。
    if not test_config:
        DB_PATH = os.getenv('DB_PATH')

        if not DB_PATH:
            raise ValueError(
                'DB_PATHが環境変数に設定されていません。'
            )

        app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{DB_PATH}"

    app.config.setdefault(
        'SQLALCHEMY_TRACK_MODIFICATIONS',
        False
    )
    engine_options = app.config.setdefault('SQLALCHEMY_ENGINE_OPTIONS', {})
    connect_args = engine_options.setdefault('connect_args', {})
    connect_args.setdefault('timeout', 30)

    db.init_app(app)

    with app.app_context():
        _configure_sqlite(app)
        db.create_all()
        # ゲーム機能の既存DB互換性を保つため、不足カラムを追加する。
        inspector = inspect(db.engine)
        if "game_players" in inspector.get_table_names():
            columns = {column["name"] for column in inspector.get_columns("game_players")}
            game_player_migrations = {
                "name": "ALTER TABLE game_players ADD COLUMN name VARCHAR(80) NOT NULL DEFAULT '開拓者'",
                "level": "ALTER TABLE game_players ADD COLUMN level INTEGER NOT NULL DEFAULT 1",
                "experience": "ALTER TABLE game_players ADD COLUMN experience INTEGER NOT NULL DEFAULT 0",
                "created_at": "ALTER TABLE game_players ADD COLUMN created_at DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'",
            }
            for column, statement in game_player_migrations.items():
                if column not in columns:
                    db.session.execute(text(statement))
            db.session.commit()
        # 報酬ルールセットの作成日時を既存DBにも補完する。
        inspector = inspect(db.engine)
        if "game_reward_rule_sets" in inspector.get_table_names():
            columns = {column["name"] for column in inspector.get_columns("game_reward_rule_sets")}
            if "created_at" not in columns:
                db.session.execute(text(
                    "ALTER TABLE game_reward_rule_sets ADD COLUMN created_at DATETIME "
                    "NOT NULL DEFAULT '1970-01-01 00:00:00'"
                ))
                db.session.commit()

        # 報酬イベント・資源取引の作成日時は後から追加されたため、既存DBにも補完する。
        inspector = inspect(db.engine)
        timestamp_migrations = {
            "game_reward_events": {
                "created_at": "ALTER TABLE game_reward_events ADD COLUMN created_at DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'",
                "processed_at": "ALTER TABLE game_reward_events ADD COLUMN processed_at DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'",
            },
            "game_resource_transactions": {
                "created_at": "ALTER TABLE game_resource_transactions ADD COLUMN created_at DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'",
            },
            # 建築テーブルのcreated_atは旧モデルに定義がなく、
            # 既存DBではNOT NULL列だけが残ってINSERTに失敗していた。
            "game_placed_buildings": {
                "created_at": "ALTER TABLE game_placed_buildings ADD COLUMN created_at DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'",
            },
        }
        existing_tables = set(inspector.get_table_names())
        for table_name, migrations in timestamp_migrations.items():
            if table_name not in existing_tables:
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column, statement in migrations.items():
                if column not in columns:
                    db.session.execute(text(statement))
        db.session.commit()

        # 既存DBにも習慣記録の拡張カラムを追加する（既存記録はduration扱い）。
        inspector = inspect(db.engine)
        if "habit_records" in inspector.get_table_names():
            columns = {column["name"] for column in inspector.get_columns("habit_records")}
            migrations = {
                "record_type": "ALTER TABLE habit_records ADD COLUMN record_type VARCHAR(20) NOT NULL DEFAULT 'duration'",
                "count_value": "ALTER TABLE habit_records ADD COLUMN count_value INTEGER",
                "memo": "ALTER TABLE habit_records ADD COLUMN memo TEXT",
            }
            for column, statement in migrations.items():
                if column not in columns:
                    db.session.execute(text(statement))
            db.session.commit()

    # PicShelfはPersonalHub本体のDBとは分離した専用SQLite DBを使用する。
    # テスト時は外部ディレクトリへの書き込みを避けるため初期化しない。
    if not app.config.get('TESTING'):
        init_picshelf_database()
        init_mahjong_database()
        init_shogi_database()
        try:
            start_scan()
        except Exception:
            # PicShelfのスキャン開始失敗でPersonalHub全体の起動を妨げない。
            app.logger.exception('PicShelf startup scan could not be started.')

    # テスト時はスケジューラーを起動しない
    if not app.config.get('TESTING'):
        app.scheduler = Scheduler(app=app)

    return app
