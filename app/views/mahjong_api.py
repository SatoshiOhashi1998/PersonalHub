"""Study Mahjong API: expectation datasets and screenshot library."""
import os
from pathlib import Path

import pandas as pd
from flask import current_app, jsonify, request, send_file

from app.services.mahjong_db import connect
from app.services.mahjong_scanner import scan_images


DATASET_ENV = {
    "main_data": "MAIN_DATA",
    "versus_two": "VERSUS_TWO",
    "no_tenpai": "NO_TENPAI",
    "deal_in_rate": "DEAL_IN_RATE",
    "hanchan_earnings": "HANCHAN_EARNINGS",
    "riichi_ev": "RIICHI_EV",
    "open_hand_ev": "OPEN_HAND_EV",
}


def _image_payload(connection, row):
    tags = connection.execute("""
        SELECT t.id,t.name FROM tags t JOIN image_tags it ON it.tag_id=t.id
        WHERE it.image_id=? ORDER BY t.name
    """, (row["id"],)).fetchall()
    return {
        "id": row["id"], "filename": row["filename"], "taken_at": row["taken_at"],
        "title": row["title"], "memo": row["memo"], "file_size": row["file_size"],
        "width": row["width"], "height": row["height"],
        "file_exists": bool(row["file_exists"]),
        "image_url": f"/api/mahjong/images/{row['id']}/file" if row["file_exists"] else None,
        "tags": [dict(tag) for tag in tags],
    }


def register_mahjong_routes(api_bp):
    @api_bp.get("/api/mahjong/expectations")
    def mahjong_expectations():
        data = {}
        warnings = []
        for key, env_name in DATASET_ENV.items():
            value = os.getenv(env_name, "").strip()
            if not value:
                data[key] = []
                warnings.append(f"{env_name}が設定されていません")
                continue
            path = Path(value).expanduser()
            try:
                if not path.is_file():
                    raise FileNotFoundError(str(path))
                frame = pd.read_csv(path)
                data[key] = frame.astype(object).where(pd.notna(frame), None).to_dict(orient="records")
            except Exception:
                current_app.logger.exception("Failed to load Mahjong dataset: %s", env_name)
                data[key] = []
                warnings.append(f"{env_name}を読み込めません")
        data["warnings"] = warnings
        return jsonify(data)

    @api_bp.get("/api/mahjong/images")
    def mahjong_list_images():
        page = max(request.args.get("page", 1, type=int), 1)
        per_page = min(max(request.args.get("per_page", 40, type=int), 1), 100)
        query = request.args.get("q", "").strip()
        tag = request.args.get("tag", "").strip()
        include_missing = request.args.get("include_missing", "false").lower() == "true"
        conditions, params = [], []
        if not include_missing:
            conditions.append("i.file_exists=1")
        if query:
            conditions.append("(i.filename LIKE ? OR i.title LIKE ? OR i.memo LIKE ?)")
            params.extend([f"%{query}%"] * 3)
        if tag:
            conditions.append("""i.id IN (SELECT it.image_id FROM image_tags it
                JOIN tags t ON t.id=it.tag_id WHERE t.name=?)""")
            params.append(tag)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with connect() as connection:
            total = connection.execute(f"SELECT COUNT(*) FROM images i{where}", params).fetchone()[0]
            rows = connection.execute(f"""
                SELECT i.* FROM images i{where}
                ORDER BY COALESCE(i.taken_at,'') DESC,i.id DESC LIMIT ? OFFSET ?
            """, [*params, per_page, (page - 1) * per_page]).fetchall()
            items = [_image_payload(connection, row) for row in rows]
        return jsonify({"items": items, "pagination": {
            "page": page, "per_page": per_page, "total": total,
            "total_pages": (total + per_page - 1) // per_page,
        }})

    @api_bp.get("/api/mahjong/images/<int:image_id>")
    def mahjong_image_detail(image_id):
        with connect() as connection:
            row = connection.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
            if row is None:
                return jsonify({"message": "画像が見つかりません。"}), 404
            return jsonify(_image_payload(connection, row))

    @api_bp.patch("/api/mahjong/images/<int:image_id>")
    def mahjong_update_image(image_id):
        payload = request.get_json(silent=True) or {}
        allowed = {"taken_at", "title", "memo", "tags"}
        if not payload or set(payload) - allowed:
            return jsonify({"message": "更新項目が不正です。"}), 400
        for key in ("taken_at", "title", "memo"):
            if key in payload and payload[key] is not None and not isinstance(payload[key], str):
                return jsonify({"message": f"{key}は文字列で指定してください。"}), 400
        if "tags" in payload and (
            not isinstance(payload["tags"], list)
            or any(not isinstance(tag, str) for tag in payload["tags"])
        ):
            return jsonify({"message": "tagsは文字列の配列で指定してください。"}), 400
        with connect() as connection:
            if not connection.execute("SELECT id FROM images WHERE id=?", (image_id,)).fetchone():
                return jsonify({"message": "画像が見つかりません。"}), 404
            fields = [key for key in ("taken_at", "title", "memo") if key in payload]
            if fields:
                assignments = ",".join(f"{key}=?" for key in fields)
                connection.execute(
                    f"UPDATE images SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    [*(payload[key] for key in fields), image_id],
                )
            if "tags" in payload:
                connection.execute("DELETE FROM image_tags WHERE image_id=?", (image_id,))
                for raw in payload["tags"]:
                    name = raw.strip()[:80]
                    if not name:
                        continue
                    connection.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (name,))
                    tag_id = connection.execute(
                        "SELECT id FROM tags WHERE name=?", (name,)
                    ).fetchone()["id"]
                    connection.execute(
                        "INSERT OR IGNORE INTO image_tags(image_id,tag_id) VALUES(?,?)",
                        (image_id, tag_id),
                    )
        return jsonify({"id": image_id, "updated": True})

    @api_bp.get("/api/mahjong/images/<int:image_id>/file")
    def mahjong_image_file(image_id):
        with connect() as connection:
            row = connection.execute(
                "SELECT file_path,file_exists FROM images WHERE id=?", (image_id,)
            ).fetchone()
        if row is None or not row["file_exists"]:
            return jsonify({"message": "画像が見つかりません。"}), 404
        root_value = os.getenv("MAHJONG_IMAGE_DIR", "").strip()
        if not root_value:
            return jsonify({"message": "MAHJONG_IMAGE_DIRが設定されていません。"}), 503
        root = Path(root_value).expanduser().resolve()
        try:
            path = Path(row["file_path"]).resolve(strict=True)
            if path != root and root not in path.parents:
                raise ValueError("画像パスが管理対象ディレクトリ外です。")
            if not path.is_file():
                raise OSError("画像ファイルがありません。")
            response = send_file(path, conditional=True)
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (OSError, ValueError):
            return jsonify({"message": "画像ファイルを読み込めません。"}), 404

    @api_bp.post("/api/mahjong/scan")
    def mahjong_scan():
        root = os.getenv("MAHJONG_IMAGE_DIR", "").strip()
        if not root:
            return jsonify({"message": "MAHJONG_IMAGE_DIRが設定されていません。"}), 400
        try:
            return jsonify({"status": "completed", **scan_images(root)})
        except ValueError as exc:
            return jsonify({"message": str(exc)}), 400
        except Exception:
            current_app.logger.exception("Mahjong image scan failed")
            return jsonify({"message": "画像スキャンに失敗しました。"}), 500

    @api_bp.get("/api/mahjong/tags")
    def mahjong_tags():
        with connect() as connection:
            rows = connection.execute("""
                SELECT t.id,t.name,COUNT(it.image_id) AS image_count
                FROM tags t LEFT JOIN image_tags it ON it.tag_id=t.id
                GROUP BY t.id ORDER BY image_count DESC,t.name
            """).fetchall()
        return jsonify({"items": [dict(row) for row in rows]})
