"""PicShelf画像フォルダのバックグラウンドスキャン。"""
import mimetypes
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from PIL import Image

from app.services.picshelf_db import get_picshelf_db_path

SUPPORTED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff",
}
_jobs = {}
_jobs_lock = threading.Lock()
_root_locks = {}


def _connect():
    connection = sqlite3.connect(get_picshelf_db_path(), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_scan_status(root_id=None):
    with _jobs_lock:
        if root_id is not None:
            job = _jobs.get(int(root_id))
            return dict(job) if job else None
        return [dict(job) for job in _jobs.values()]


def start_scan(root_id=None):
    """指定ルート、または有効な全ルートのスキャンを開始する。"""
    with _connect() as connection:
        if root_id is None:
            roots = connection.execute(
                "SELECT id, path, name FROM image_roots WHERE enabled = 1 ORDER BY id"
            ).fetchall()
        else:
            roots = connection.execute(
                "SELECT id, path, name FROM image_roots WHERE enabled = 1 AND id = ?",
                (int(root_id),),
            ).fetchall()

    if root_id is not None and not roots:
        raise LookupError("指定された画像フォルダが見つかりません。")

    started = []
    skipped = []
    for root in roots:
        rid = root["id"]
        with _jobs_lock:
            lock = _root_locks.setdefault(rid, threading.Lock())
            if lock.locked():
                skipped.append(rid)
                continue
            lock.acquire()
            job = {
                "root_id": rid,
                "root_name": root["name"],
                "status": "queued",
                "files_found": 0,
                "added_count": 0,
                "updated_count": 0,
                "missing_count": 0,
                "error_count": 0,
                "started_at": datetime.now().astimezone().isoformat(),
                "finished_at": None,
                "message": "スキャンを開始しています。",
            }
            _jobs[rid] = job
        thread = threading.Thread(
            target=_scan_worker,
            args=(dict(root), lock),
            daemon=True,
            name=f"PicShelfScan-{rid}",
        )
        thread.start()
        started.append(rid)

    return {"started_root_ids": started, "already_running_root_ids": skipped}


def _scan_worker(root, root_lock):
    root_id = root["id"]
    root_path = Path(root["path"])
    seen = set()
    errors = []
    added = updated = found = 0
    history_id = None

    def update_job(**values):
        with _jobs_lock:
            current = _jobs.get(root_id)
            if current:
                current.update(values)

    try:
        update_job(status="running", message="画像ファイルを検索しています。")
        if not root_path.is_dir():
            raise OSError("画像フォルダにアクセスできません。")

        with _connect() as connection:
            cursor = connection.execute(
                "INSERT INTO scan_history (root_id, status) VALUES (?, 'running')",
                (root_id,),
            )
            history_id = cursor.lastrowid
            connection.commit()

        def on_walk_error(exc):
            errors.append(str(exc))
            update_job(error_count=len(errors), message="一部のフォルダにアクセスできません。")

        for current_dir, dirnames, filenames in os.walk(
            root_path, topdown=True, onerror=on_walk_error, followlinks=False
        ):
            # シンボリックリンク先のディレクトリは走査対象にしない。
            dirnames[:] = [
                name for name in dirnames
                if not (Path(current_dir) / name).is_symlink()
            ]
            for filename in filenames:
                path = Path(current_dir) / filename
                if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                try:
                    resolved = path.resolve(strict=True)
                    if os.path.commonpath([str(root_path), str(resolved)]) != str(root_path):
                        continue
                    stat = resolved.stat()
                    if not resolved.is_file():
                        continue
                    relative_path = resolved.relative_to(root_path).as_posix()
                    seen.add(relative_path)
                    found += 1
                    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                    try:
                        with Image.open(resolved) as image:
                            width, height = image.size
                    except Exception:
                        width = height = None

                    with _connect() as connection:
                        existing = connection.execute(
                            "SELECT id, file_size, file_modified_at, file_exists, width, height "
                            "FROM images WHERE root_id = ? AND relative_path = ?",
                            (root_id, relative_path),
                        ).fetchone()
                        if existing is None:
                            connection.execute(
                                """
                                INSERT INTO images
                                    (root_id, relative_path, filename, mime_type,
                                     file_size, file_modified_at, width, height, file_exists)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                                """,
                                (root_id, relative_path, filename, mime_type,
                                 stat.st_size, stat.st_mtime, width, height),
                            )
                            added += 1
                        elif (
                            existing["file_size"] != stat.st_size
                            or existing["file_modified_at"] != stat.st_mtime
                            or not existing["file_exists"]
                            or existing["width"] is None
                            or existing["height"] is None
                        ):
                            connection.execute(
                                """
                                UPDATE images
                                SET filename = ?, mime_type = ?, file_size = ?,
                                    file_modified_at = ?, width = ?, height = ?, file_exists = 1,
                                    updated_at = CURRENT_TIMESTAMP
                                WHERE id = ?
                                """,
                                (filename, mime_type, stat.st_size, stat.st_mtime,
                                 width, height, existing["id"]),
                            )
                            updated += 1
                        connection.commit()
                    if found % 25 == 0:
                        update_job(
                            files_found=found, added_count=added,
                            updated_count=updated, error_count=len(errors),
                        )
                except (OSError, ValueError) as exc:
                    errors.append(str(exc))
                    update_job(error_count=len(errors))

        missing = 0
        # 一部でも走査できない箇所があれば、未検出ファイルを消失扱いにしない。
        if not errors:
            with _connect() as connection:
                rows = connection.execute(
                    "SELECT id, relative_path FROM images WHERE root_id = ? AND file_exists = 1",
                    (root_id,),
                ).fetchall()
                missing_ids = [row["id"] for row in rows if row["relative_path"] not in seen]
                if missing_ids:
                    connection.executemany(
                        "UPDATE images SET file_exists = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        [(image_id,) for image_id in missing_ids],
                    )
                    missing = len(missing_ids)
                connection.commit()

        status = "completed" if not errors else "completed_with_errors"
        message = (
            "スキャンが完了しました。"
            if not errors else
            "一部のフォルダを読み取れなかったため、消失判定は行っていません。"
        )
        with _connect() as connection:
            if history_id is not None:
                connection.execute(
                    """
                    UPDATE scan_history
                    SET finished_at = ?, status = ?, added_count = ?,
                        updated_count = ?, missing_count = ?, error_count = ?
                    WHERE id = ?
                    """,
                    (datetime.now().astimezone().isoformat(), status, added,
                     updated, missing, len(errors), history_id),
                )
                connection.commit()
        update_job(
            status=status, files_found=found, added_count=added,
            updated_count=updated, missing_count=missing,
            error_count=len(errors), finished_at=datetime.now().astimezone().isoformat(),
            message=message,
        )
    except Exception:
        with _connect() as connection:
            if history_id is not None:
                connection.execute(
                    """
                    UPDATE scan_history SET finished_at = ?, status = 'failed',
                        added_count = ?, updated_count = ?, error_count = ?
                    WHERE id = ?
                    """,
                    (datetime.now().astimezone().isoformat(), added, updated,
                     max(len(errors), 1), history_id),
                )
                connection.commit()
        update_job(
            status="failed", files_found=found, added_count=added,
            updated_count=updated, error_count=max(len(errors), 1),
            finished_at=datetime.now().astimezone().isoformat(),
            message="スキャンに失敗しました。画像フォルダへのアクセスを確認してください。",
        )
    finally:
        root_lock.release()
