"""指定フォルダ内の将棋画像をSHA-256で識別してDBへ同期する。"""
import hashlib
import os
from datetime import datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.services.shogi_db import connect

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}


def _digest(path):
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def scan_images(root_directory):
    root = Path(root_directory).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"将棋画像ディレクトリが存在しません: {root}")

    added = updated = errors = 0
    seen_hashes = set()
    with connect() as connection:
        cursor = connection.execute("INSERT INTO scan_history(status) VALUES('running')")
        scan_id = cursor.lastrowid
        try:
            for current, directories, filenames in os.walk(root, followlinks=False):
                current_path = Path(current)
                directories[:] = sorted(
                    name for name in directories if not (current_path / name).is_symlink()
                )
                for filename in filenames:
                    path = current_path / filename
                    if path.suffix.lower() not in SUPPORTED_EXTENSIONS or path.is_symlink():
                        continue
                    try:
                        resolved = path.resolve(strict=True)
                        if os.path.commonpath([str(root), str(resolved)]) != str(root):
                            continue
                        stat = resolved.stat()
                        digest = _digest(resolved)
                        seen_hashes.add(digest)
                        width = height = None
                        try:
                            with Image.open(resolved) as image:
                                width, height = image.size
                                image.verify()
                        except (UnidentifiedImageError, OSError):
                            pass

                        existing = connection.execute(
                            "SELECT id FROM images WHERE sha256=?", (digest,)
                        ).fetchone()
                        file_date = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat()
                        if existing:
                            connection.execute("""
                                UPDATE images SET file_path=?,filename=?,file_size=?,
                                    file_modified_at=?,width=?,height=?,
                                    taken_at=COALESCE(taken_at,?),file_exists=1,
                                    updated_at=CURRENT_TIMESTAMP WHERE id=?
                            """, (str(resolved), filename, stat.st_size, stat.st_mtime,
                                  width, height, file_date, existing["id"]))
                            updated += 1
                        else:
                            connection.execute("""
                                INSERT INTO images
                                    (sha256,file_path,filename,taken_at,title,file_size,
                                     file_modified_at,width,height,file_exists)
                                VALUES (?,?,?,?,?,?,?,?,?,1)
                            """, (digest, str(resolved), filename, file_date, path.stem,
                                  stat.st_size, stat.st_mtime, width, height))
                            added += 1
                    except (OSError, ValueError):
                        errors += 1

            missing = 0
            # 完全に走査できた場合だけ、検出されなかった画像をmissingにする。
            if errors == 0:
                rows = connection.execute(
                    "SELECT id,sha256 FROM images WHERE file_exists=1"
                ).fetchall()
                for row in rows:
                    if row["sha256"] not in seen_hashes:
                        connection.execute(
                            "UPDATE images SET file_exists=0,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                            (row["id"],),
                        )
                        missing += 1
            connection.execute("""
                UPDATE scan_history SET finished_at=CURRENT_TIMESTAMP,status=?,
                    added_count=?,updated_count=?,missing_count=?,error_count=? WHERE id=?
            """, ("completed" if errors == 0 else "completed_with_errors",
                  added, updated, missing, errors, scan_id))
            return {"added": added, "updated": updated, "missing": missing, "errors": errors}
        except Exception:
            connection.execute(
                "UPDATE scan_history SET finished_at=CURRENT_TIMESTAMP,status='failed' WHERE id=?",
                (scan_id,),
            )
            raise
