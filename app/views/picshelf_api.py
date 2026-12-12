"""PicShelf API endpoints."""
import os
import sqlite3
from pathlib import Path

from flask import jsonify, request, send_file

from app.services.picshelf_db import (
    get_image_roots,
    get_picshelf_db_path,
    init_picshelf_database,
)
from app.services.picshelf_scanner import get_scan_status, start_scan
from app.services.picshelf_thumbnails import get_thumbnail_path


def _connect():
    connection = sqlite3.connect(get_picshelf_db_path(), timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def register_picshelf_routes(api_bp):
    @api_bp.get("/api/picshelf/health")
    def picshelf_health():
        try:
            db_path = init_picshelf_database()
            roots = get_image_roots()
            return jsonify({
                "status": "ok",
                "service": "PicShelf",
                "database": {
                    "configured": True,
                    "available": db_path.is_file(),
                },
                "image_roots": {
                    "configured": len(roots),
                    "available": sum(1 for root in roots if root["exists"]),
                    "unavailable": sum(1 for root in roots if not root["exists"]),
                },
            })
        except Exception:
            return jsonify({
                "status": "error",
                "service": "PicShelf",
                "message": "PicShelfの初期化に失敗しました。",
            }), 500

    @api_bp.get("/api/picshelf/roots")
    def picshelf_roots():
        try:
            with _connect() as connection:
                rows = connection.execute(
                    """
                    SELECT r.id, r.name, r.path, r.enabled,
                           COUNT(i.id) AS image_count,
                           SUM(CASE WHEN i.file_exists = 1 THEN 1 ELSE 0 END) AS existing_count,
                           SUM(CASE WHEN i.file_exists = 0 THEN 1 ELSE 0 END) AS missing_count
                    FROM image_roots r
                    LEFT JOIN images i ON i.root_id = r.id
                    GROUP BY r.id
                    ORDER BY r.id
                    """
                ).fetchall()
            return jsonify({"items": [{
                "id": row["id"],
                "name": row["name"],
                "enabled": bool(row["enabled"]),
                "available": Path(row["path"]).is_dir(),
                "image_count": row["image_count"],
                "existing_count": row["existing_count"] or 0,
                "missing_count": row["missing_count"] or 0,
            } for row in rows]})
        except Exception:
            return jsonify({"message": "画像フォルダの取得に失敗しました。"}), 500

    @api_bp.post("/api/picshelf/scan")
    def picshelf_start_scan():
        payload = request.get_json(silent=True) or {}
        root_id = payload.get("root_id")
        if root_id is not None:
            try:
                root_id = int(root_id)
                if root_id < 1:
                    raise ValueError
            except (TypeError, ValueError):
                return jsonify({"message": "root_idが不正です。"}), 400
        try:
            result = start_scan(root_id)
            return jsonify(result), 202
        except LookupError as exc:
            return jsonify({"message": str(exc)}), 404
        except Exception:
            return jsonify({"message": "スキャンを開始できませんでした。"}), 500

    @api_bp.get("/api/picshelf/scan/status")
    def picshelf_scan_status():
        return jsonify({"items": get_scan_status()})

    @api_bp.get("/api/picshelf/scan/status/<int:root_id>")
    def picshelf_scan_status_by_root(root_id):
        status = get_scan_status(root_id)
        if status is None:
            return jsonify({"message": "スキャン履歴がありません。"}), 404
        return jsonify(status)

    @api_bp.get("/api/picshelf/images")
    def picshelf_list_images():
        try:
            page = max(request.args.get("page", 1, type=int), 1)
            per_page = min(max(request.args.get("per_page", 40, type=int), 1), 100)
            query = request.args.get("q", "").strip()
            root_id = request.args.get("root_id", type=int)
            favorite = request.args.get("favorite")
            include_missing = request.args.get("include_missing", "false").lower() == "true"
            conditions = []
            params = []
            if not include_missing:
                conditions.append("i.file_exists = 1")
            if query:
                conditions.append("(i.filename LIKE ? OR i.title LIKE ?)")
                params.extend([f"%{query}%", f"%{query}%"])
            if root_id is not None:
                conditions.append("i.root_id = ?")
                params.append(root_id)
            if favorite in {"true", "false"}:
                conditions.append("i.is_favorite = ?")
                params.append(1 if favorite == "true" else 0)
            where = " WHERE " + " AND ".join(conditions) if conditions else ""

            with _connect() as connection:
                total = connection.execute(
                    f"SELECT COUNT(*) FROM images i{where}", params
                ).fetchone()[0]
                rows = connection.execute(
                    f"""
                    SELECT i.id, i.root_id, r.name AS root_name, i.relative_path,
                           i.filename, i.title, i.description, i.file_exists,
                           i.is_favorite, i.mime_type, i.file_size, i.width, i.height,
                           i.file_modified_at, i.created_at, i.updated_at
                    FROM images i
                    JOIN image_roots r ON r.id = i.root_id
                    {where}
                    ORDER BY i.file_modified_at DESC, i.id DESC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, per_page, (page - 1) * per_page],
                ).fetchall()
            return jsonify({
                "items": [{
                    "id": row["id"],
                    "root_id": row["root_id"],
                    "root_name": row["root_name"],
                    "relative_path": row["relative_path"],
                    "filename": row["filename"],
                    "title": row["title"],
                    "description": row["description"],
                    "file_exists": bool(row["file_exists"]),
                    "is_favorite": bool(row["is_favorite"]),
                    "mime_type": row["mime_type"],
                    "file_size": row["file_size"],
                    "width": row["width"],
                    "height": row["height"],
                    "file_modified_at": row["file_modified_at"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "file_url": f"/api/picshelf/images/{row['id']}/file" if row["file_exists"] else None,
                    "thumbnail_url": f"/api/picshelf/images/{row['id']}/thumbnail" if row["file_exists"] else None,
                } for row in rows],
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "total_pages": (total + per_page - 1) // per_page,
                },
            })
        except Exception:
            return jsonify({"message": "画像一覧の取得に失敗しました。"}), 500

    @api_bp.get("/api/picshelf/images/<int:image_id>/file")
    def picshelf_image_file(image_id):
        try:
            with _connect() as connection:
                row = connection.execute(
                    """
                    SELECT i.relative_path, i.file_exists, r.path AS root_path
                    FROM images i JOIN image_roots r ON r.id = i.root_id
                    WHERE i.id = ?
                    """,
                    (image_id,),
                ).fetchone()
            if row is None or not row["file_exists"]:
                return jsonify({"message": "画像が見つかりません。"}), 404

            root_path = Path(row["root_path"]).resolve()
            image_path = (root_path / row["relative_path"]).resolve(strict=True)
            if os.path.commonpath([str(root_path), str(image_path)]) != str(root_path):
                return jsonify({"message": "画像パスが不正です。"}), 403
            if not image_path.is_file():
                return jsonify({"message": "画像が見つかりません。"}), 404
            return send_file(image_path, conditional=True)
        except (OSError, ValueError):
            return jsonify({"message": "画像ファイルを読み込めません。"}), 404


    @api_bp.get("/api/picshelf/images/<int:image_id>/thumbnail")
    def picshelf_image_thumbnail(image_id):
        try:
            with _connect() as connection:
                row = connection.execute(
                    """
                    SELECT i.relative_path, i.file_exists, i.file_size,
                           i.file_modified_at, r.path AS root_path
                    FROM images i JOIN image_roots r ON r.id = i.root_id
                    WHERE i.id = ?
                    """,
                    (image_id,),
                ).fetchone()
            if row is None or not row["file_exists"]:
                return jsonify({"message": "画像が見つかりません。"}), 404

            root_path = Path(row["root_path"]).resolve()
            image_path = (root_path / row["relative_path"]).resolve(strict=True)
            if os.path.commonpath([str(root_path), str(image_path)]) != str(root_path):
                return jsonify({"message": "画像パスが不正です。"}), 403
            thumbnail_path = get_thumbnail_path(
                image_id, image_path, row["file_size"], row["file_modified_at"]
            )
            response = send_file(
                thumbnail_path,
                mimetype="image/jpeg",
                conditional=True,
                max_age=86400,
            )
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (OSError, ValueError):
            return jsonify({"message": "サムネイルを生成・読み込みできません。"}), 404
        except Exception:
            return jsonify({"message": "サムネイルの処理に失敗しました。"}), 500


    @api_bp.patch("/api/picshelf/images/<int:image_id>/favorite")
    def picshelf_update_favorite(image_id):
        payload = request.get_json(silent=True) or {}
        is_favorite = payload.get("is_favorite")
        if not isinstance(is_favorite, bool):
            return jsonify({"message": "is_favoriteにはtrueまたはfalseを指定してください。"}), 400
        try:
            with _connect() as connection:
                cursor = connection.execute(
                    "UPDATE images SET is_favorite = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (1 if is_favorite else 0, image_id),
                )
                if cursor.rowcount == 0:
                    return jsonify({"message": "画像が見つかりません。"}), 404
                connection.commit()
            return jsonify({"id": image_id, "is_favorite": is_favorite})
        except Exception:
            return jsonify({"message": "お気に入りの更新に失敗しました。"}), 500
