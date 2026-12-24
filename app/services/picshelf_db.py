"""PicShelf専用SQLiteデータベースの初期化と接続設定。"""
import os
import sqlite3
from pathlib import Path

SQLITE_TIMEOUT_SECONDS = 30
SQLITE_BUSY_TIMEOUT_MS = SQLITE_TIMEOUT_SECONDS * 1000


def get_picshelf_db_path():
    configured = os.getenv("PICSHELF_DB_PATH")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path(__file__).resolve().parents[2] / "data" / "picshelf.db").resolve()


def connect_picshelf_database():
    """Open a PicShelf connection with consistent lock-wait and FK settings."""
    connection = sqlite3.connect(
        get_picshelf_db_path(),
        timeout=SQLITE_TIMEOUT_SECONDS,
    )
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_image_roots():
    """PICSHELF_IMAGE_DIRSをPersonalHub共通の|区切り形式で読み込む。"""
    raw = os.getenv("PICSHELF_IMAGE_DIRS", "")
    roots = []
    for item in raw.split("|"):
        value = item.strip()
        if value:
            path = Path(value).expanduser()
            roots.append({
                "path": str(path.resolve()),
                "name": path.name or str(path),
                "exists": path.is_dir(),
            })
    return roots


def init_picshelf_database():
    db_path = get_picshelf_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with connect_picshelf_database() as connection:
        mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError(
                f"PicShelf SQLite WAL mode could not be enabled (current mode: {mode!r})."
            )
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS image_roots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                root_id INTEGER NOT NULL,
                relative_path TEXT NOT NULL,
                filename TEXT NOT NULL,
                title TEXT,
                description TEXT,
                file_exists INTEGER NOT NULL DEFAULT 1,
                is_favorite INTEGER NOT NULL DEFAULT 0,
                mime_type TEXT,
                file_size INTEGER,
                width INTEGER,
                height INTEGER,
                file_modified_at REAL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(root_id, relative_path),
                FOREIGN KEY(root_id) REFERENCES image_roots(id)
            );

            CREATE INDEX IF NOT EXISTS idx_picshelf_images_exists
                ON images(file_exists);
            CREATE INDEX IF NOT EXISTS idx_picshelf_images_favorite
                ON images(is_favorite);

            CREATE TABLE IF NOT EXISTS tags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS image_tags (
                image_id INTEGER NOT NULL,
                tag_id INTEGER NOT NULL,
                PRIMARY KEY(image_id, tag_id),
                FOREIGN KEY(image_id) REFERENCES images(id) ON DELETE CASCADE,
                FOREIGN KEY(tag_id) REFERENCES tags(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS scan_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                root_id INTEGER NOT NULL,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                finished_at TEXT,
                status TEXT NOT NULL DEFAULT 'running',
                added_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                missing_count INTEGER NOT NULL DEFAULT 0,
                error_count INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY(root_id) REFERENCES image_roots(id)
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )

        for root in get_image_roots():
            connection.execute(
                """
                INSERT INTO image_roots (path, name, enabled)
                VALUES (?, ?, 1)
                ON CONFLICT(path) DO UPDATE SET name = excluded.name, enabled = 1
                """,
                (root["path"], root["name"]),
            )
        connection.commit()

    return db_path
