"""
Flaskアプリケーションモジュール
"""

import os
from datetime import timedelta
from sqlalchemy import inspect, text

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

    db.init_app(app)

    with app.app_context():
        db.create_all()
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
