"""PicShelf API endpoints: library, metadata, tags, upload and scan management."""
import mimetypes
import os
import re
import sqlite3
import uuid
import shutil
import secrets
import time

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.security import check_password_hash
from flask import make_response
from pathlib import Path

from flask import jsonify, request, send_file
from PIL import Image

from app.services.picshelf_db import get_image_roots, get_picshelf_db_path, init_picshelf_database
from app.services.picshelf_scanner import get_scan_status, start_scan
from app.services.picshelf_thumbnails import get_thumbnail_path, get_thumbnail_cache_dir

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
MAX_UPLOAD_BYTES = int(os.getenv("PICSHELF_MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))
_LOGIN_ATTEMPTS = {}
_LOGIN_LOCK_SECONDS = 900
_LOGIN_WINDOW_SECONDS = 300
_LOGIN_MAX_ATTEMPTS = 5
_SESSION_SECRET = os.getenv("PICSHELF_SESSION_SECRET") or os.getenv("SECRET_KEY") or secrets.token_urlsafe(48)


def _auth_enabled():
    return bool(os.getenv("PICSHELF_PASSWORD_HASH", "").strip())


def _serializer():
    return URLSafeTimedSerializer(_SESSION_SECRET, salt="picshelf-session-v1")


def _authenticated():
    token = request.cookies.get("picshelf_session", "")
    if not token:
        return False
    try:
        return _serializer().loads(token, max_age=12 * 60 * 60) == "picshelf-user"
    except (BadSignature, SignatureExpired):
        return False


def _connect():
    connection = sqlite3.connect(get_picshelf_db_path(), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _image_payload(row, tags=None):
    return {
        "id": row["id"], "root_id": row["root_id"], "root_name": row["root_name"],
        "relative_path": row["relative_path"], "filename": row["filename"],
        "title": row["title"], "description": row["description"],
        "file_exists": bool(row["file_exists"]), "is_favorite": bool(row["is_favorite"]),
        "mime_type": row["mime_type"], "file_size": row["file_size"],
        "width": row["width"], "height": row["height"],
        "file_modified_at": row["file_modified_at"], "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "file_url": f"/api/picshelf/images/{row['id']}/file" if row["file_exists"] else None,
        "thumbnail_url": f"/api/picshelf/images/{row['id']}/thumbnail" if row["file_exists"] else None,
        "tags": tags if tags is not None else [],
    }



def _apply_obsidian_tags(connection, image_id, tags):
    """Markdownのタグを画像に追加する。既存タグは削除しない。"""
    for value in tags:
        tag = str(value).strip()[:80]
        if not tag:
            continue
        connection.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (tag,))
        tag_id = connection.execute(
            "SELECT id FROM tags WHERE name=?", (tag,)
        ).fetchone()["id"]
        connection.execute(
            "INSERT OR IGNORE INTO image_tags(image_id,tag_id) VALUES(?,?)",
            (image_id, tag_id),
        )

def _safe_image_path(root_path, relative_path):
    root = Path(root_path).resolve()
    path = (root / relative_path).resolve(strict=True)
    if os.path.commonpath([str(root), str(path)]) != str(root):
        raise ValueError("画像パスが不正です。")
    if not path.is_file():
        raise OSError("画像ファイルがありません。")
    return path


def register_picshelf_routes(api_bp):
    @api_bp.before_app_request
    def picshelf_auth_guard():
        if not request.path.startswith("/api/picshelf/") or not _auth_enabled():
            return None
        if request.path in {"/api/picshelf/auth/status", "/api/picshelf/auth/login", "/api/picshelf/health"}:
            return None
        if not _authenticated():
            return jsonify({"message": "ログインが必要です。", "auth_required": True}), 401
        return None

    @api_bp.get("/api/picshelf/auth/status")
    def picshelf_auth_status():
        return jsonify({"auth_required": _auth_enabled(), "authenticated": (not _auth_enabled()) or _authenticated()})

    @api_bp.post("/api/picshelf/auth/login")
    def picshelf_auth_login():
        password_hash = os.getenv("PICSHELF_PASSWORD_HASH", "").strip()
        if not password_hash:
            return jsonify({"auth_required": False, "authenticated": True})
        address = request.remote_addr or "unknown"
        now = time.time()
        attempts = _LOGIN_ATTEMPTS.get(address, {"count": 0, "window": now, "locked_until": 0})
        if attempts["locked_until"] > now:
            return jsonify({"message": "ログイン試行が多すぎます。しばらく待ってから再試行してください。"}), 429
        if now - attempts["window"] > _LOGIN_WINDOW_SECONDS:
            attempts = {"count": 0, "window": now, "locked_until": 0}
        payload = request.get_json(silent=True) or {}
        password = payload.get("password", "")
        if not isinstance(password, str) or not check_password_hash(password_hash, password):
            attempts["count"] += 1
            if attempts["count"] >= _LOGIN_MAX_ATTEMPTS:
                attempts["locked_until"] = now + _LOGIN_LOCK_SECONDS
            _LOGIN_ATTEMPTS[address] = attempts
            return jsonify({"message": "パスワードが正しくありません。"}), 401
        _LOGIN_ATTEMPTS.pop(address, None)
        response = make_response(jsonify({"authenticated": True}))
        response.set_cookie("picshelf_session", _serializer().dumps("picshelf-user"),
            max_age=12 * 60 * 60, httponly=True, secure=request.is_secure,
            samesite="Lax", path="/api/picshelf")
        return response

    @api_bp.post("/api/picshelf/auth/logout")
    def picshelf_auth_logout():
        response = make_response(jsonify({"authenticated": False}))
        response.delete_cookie("picshelf_session", path="/api/picshelf", httponly=True, samesite="Lax")
        return response

    @api_bp.get("/api/picshelf/health")
    def picshelf_health():
        try:
            db_path = init_picshelf_database()
            roots = get_image_roots()
            return jsonify({"status": "ok", "service": "PicShelf",
                "database": {"configured": True, "available": db_path.is_file()},
                "image_roots": {"configured": len(roots), "available": sum(r["exists"] for r in roots),
                                "unavailable": sum(not r["exists"] for r in roots)}})
        except Exception:
            return jsonify({"status": "error", "service": "PicShelf", "message": "PicShelfの初期化に失敗しました。"}), 500

    @api_bp.get("/api/picshelf/dashboard")
    def picshelf_dashboard():
        with _connect() as c:
            stats = c.execute("""SELECT COUNT(*) total,
                SUM(CASE WHEN file_exists=1 THEN 1 ELSE 0 END) existing,
                SUM(CASE WHEN file_exists=0 THEN 1 ELSE 0 END) missing,
                SUM(CASE WHEN is_favorite=1 THEN 1 ELSE 0 END) favorites
                FROM images""").fetchone()
            roots = c.execute("""SELECT r.id,r.name,COUNT(i.id) total,
                SUM(CASE WHEN i.file_exists=1 THEN 1 ELSE 0 END) existing
                FROM image_roots r LEFT JOIN images i ON i.root_id=r.id
                GROUP BY r.id ORDER BY r.id""").fetchall()
            recent = c.execute("""SELECT i.*,r.name root_name FROM images i
                JOIN image_roots r ON r.id=i.root_id WHERE i.file_exists=1
                ORDER BY i.created_at DESC,i.id DESC LIMIT 12""").fetchall()
            fav = c.execute("""SELECT i.*,r.name root_name FROM images i
                JOIN image_roots r ON r.id=i.root_id WHERE i.file_exists=1 AND i.is_favorite=1
                ORDER BY i.updated_at DESC LIMIT 12""").fetchall()
        return jsonify({"stats": {k: (stats[k] or 0) for k in ("total","existing","missing","favorites")},
            "roots": [dict(r) for r in roots],
            "recent": [_image_payload(r) for r in recent],
            "favorites": [_image_payload(r) for r in fav]})

    @api_bp.get("/api/picshelf/roots")
    def picshelf_roots():
        with _connect() as c:
            rows = c.execute("""SELECT r.id,r.name,r.path,r.enabled,COUNT(i.id) image_count,
                SUM(CASE WHEN i.file_exists=1 THEN 1 ELSE 0 END) existing_count,
                SUM(CASE WHEN i.file_exists=0 THEN 1 ELSE 0 END) missing_count
                FROM image_roots r LEFT JOIN images i ON i.root_id=r.id
                GROUP BY r.id ORDER BY r.id""").fetchall()
        return jsonify({"items": [{"id":r["id"],"name":r["name"],"path":r["path"],
            "enabled":bool(r["enabled"]),"available":Path(r["path"]).is_dir(),
            "image_count":r["image_count"],"existing_count":r["existing_count"] or 0,
            "missing_count":r["missing_count"] or 0} for r in rows]})

    @api_bp.get("/api/picshelf/directories")
    def picshelf_directories():
        """環境変数で登録された親フォルダ配下のディレクトリを再帰的に返す。"""
        with _connect() as connection:
            roots = connection.execute(
                "SELECT id, name, path FROM image_roots WHERE enabled = 1 ORDER BY id"
            ).fetchall()

        items = []
        for root in roots:
            root_path = Path(root["path"]).resolve()
            if not root_path.is_dir():
                continue
            items.append({
                "root_id": root["id"], "root_name": root["name"],
                "relative_path": "", "name": root["name"], "depth": 0,
            })
            for current_dir, dirnames, _filenames in os.walk(
                root_path, topdown=True, followlinks=False
            ):
                current = Path(current_dir)
                dirnames[:] = sorted(
                    name for name in dirnames
                    if not (current / name).is_symlink()
                )
                for dirname in dirnames:
                    directory = current / dirname
                    try:
                        resolved = directory.resolve(strict=True)
                        if os.path.commonpath([str(root_path), str(resolved)]) != str(root_path):
                            continue
                        relative = resolved.relative_to(root_path).as_posix()
                        items.append({
                            "root_id": root["id"], "root_name": root["name"],
                            "relative_path": relative, "name": dirname,
                            "depth": len(Path(relative).parts),
                        })
                    except (OSError, ValueError):
                        continue

            # 初期状態でもアップロード先として選べる仮想ディレクトリ。
            if not any(x["root_id"] == root["id"] and x["relative_path"] == "PicShelf-Uploads" for x in items):
                items.append({
                    "root_id": root["id"], "root_name": root["name"],
                    "relative_path": "PicShelf-Uploads", "name": "PicShelf-Uploads",
                    "depth": 1,
                })
        return jsonify({"items": items})

    @api_bp.post("/api/picshelf/scan")
    def picshelf_start_scan():
        payload = request.get_json(silent=True) or {}
        root_id = payload.get("root_id")
        if root_id is not None:
            try:
                root_id = int(root_id)
                if root_id < 1: raise ValueError
            except (TypeError, ValueError):
                return jsonify({"message":"root_idが不正です。"}),400
        try: return jsonify(start_scan(root_id)),202
        except LookupError as exc: return jsonify({"message":str(exc)}),404
        except Exception: return jsonify({"message":"スキャンを開始できませんでした。"}),500

    @api_bp.get("/api/picshelf/scan/status")
    def picshelf_scan_status():
        return jsonify({"items":get_scan_status()})

    @api_bp.get("/api/picshelf/scan/history")
    def picshelf_scan_history():
        with _connect() as c:
            rows=c.execute("""SELECT h.*,r.name root_name FROM scan_history h
                JOIN image_roots r ON r.id=h.root_id ORDER BY h.id DESC LIMIT 50""").fetchall()
        return jsonify({"items":[dict(r) for r in rows]})

    @api_bp.get("/api/picshelf/images")
    def picshelf_list_images():
        try:
            page=max(request.args.get("page",1,type=int),1)
            per_page=min(max(request.args.get("per_page",40,type=int),1),100)
            query=request.args.get("q","").strip()
            root_id=request.args.get("root_id",type=int)
            favorite=request.args.get("favorite")
            include_missing=request.args.get("include_missing","false").lower()=="true"
            sort=request.args.get("sort","date_desc")
            tag_ids=[int(v) for v in request.args.getlist("tag") if v.isdigit()]
            conditions=[]; params=[]
            if not include_missing: conditions.append("i.file_exists=1")
            if query:
                conditions.append("(i.filename LIKE ? OR i.title LIKE ? OR i.description LIKE ?)")
                params.extend([f"%{query}%"]*3)
            if root_id is not None: conditions.append("i.root_id=?"); params.append(root_id)
            if favorite in ("true","false"): conditions.append("i.is_favorite=?"); params.append(1 if favorite=="true" else 0)
            if tag_ids:
                conditions.append("i.id IN (SELECT image_id FROM image_tags WHERE tag_id IN ("+
                    ",".join("?" for _ in tag_ids)+") GROUP BY image_id HAVING COUNT(DISTINCT tag_id)=?)")
                params.extend(tag_ids); params.append(len(set(tag_ids)))
            where=" WHERE "+" AND ".join(conditions) if conditions else ""
            order={"date_desc":"i.file_modified_at DESC,i.id DESC","date_asc":"i.file_modified_at ASC,i.id ASC",
                   "name_asc":"i.filename COLLATE NOCASE ASC","name_desc":"i.filename COLLATE NOCASE DESC",
                   "size_desc":"i.file_size DESC","size_asc":"i.file_size ASC"}.get(sort,"i.file_modified_at DESC,i.id DESC")
            with _connect() as c:
                total=c.execute(f"SELECT COUNT(*) FROM images i{where}",params).fetchone()[0]
                rows=c.execute(f"""SELECT i.*,r.name root_name FROM images i JOIN image_roots r ON r.id=i.root_id
                    {where} ORDER BY {order} LIMIT ? OFFSET ?""",[*params,per_page,(page-1)*per_page]).fetchall()
                tag_map={}
                if rows:
                    ids=[r["id"] for r in rows]
                    for tr in c.execute("SELECT it.image_id,t.id,t.name FROM image_tags it JOIN tags t ON t.id=it.tag_id WHERE it.image_id IN ("+",".join("?" for _ in ids)+")",ids):
                        tag_map.setdefault(tr["image_id"],[]).append({"id":tr["id"],"name":tr["name"]})
            return jsonify({"items":[_image_payload(r,tag_map.get(r["id"],[])) for r in rows],
                "pagination":{"page":page,"per_page":per_page,"total":total,"total_pages":(total+per_page-1)//per_page}})
        except Exception:
            return jsonify({"message":"画像一覧の取得に失敗しました。"}),500

    @api_bp.get("/api/picshelf/images/<int:image_id>")
    def picshelf_image_detail(image_id):
        with _connect() as c:
            row=c.execute("SELECT i.*,r.name root_name FROM images i JOIN image_roots r ON r.id=i.root_id WHERE i.id=?",(image_id,)).fetchone()
            if row is None:return jsonify({"message":"画像が見つかりません。"}),404
            tags=[{"id":x["id"],"name":x["name"]} for x in c.execute("SELECT t.id,t.name FROM tags t JOIN image_tags it ON it.tag_id=t.id WHERE it.image_id=? ORDER BY t.name",(image_id,))]
        return jsonify(_image_payload(row,tags))

    @api_bp.patch("/api/picshelf/images/<int:image_id>")
    def picshelf_update_image(image_id):
        payload=request.get_json(silent=True) or {}
        allowed={"title","description","is_favorite"}
        if not payload or set(payload)-allowed:return jsonify({"message":"更新項目が不正です。"}),400
        updates=[]; values=[]
        for key in ("title","description"):
            if key in payload:
                value=payload[key]
                if value is not None and not isinstance(value,str):return jsonify({"message":f"{key}は文字列で指定してください。"}),400
                updates.append(f"{key}=?"); values.append(value.strip() if value else None)
        if "is_favorite" in payload:
            if not isinstance(payload["is_favorite"],bool):return jsonify({"message":"is_favoriteは真偽値で指定してください。"}),400
            updates.append("is_favorite=?");values.append(int(payload["is_favorite"]))
        updates.append("updated_at=CURRENT_TIMESTAMP");values.append(image_id)
        with _connect() as c:
            cur=c.execute(f"UPDATE images SET {','.join(updates)} WHERE id=?",values);c.commit()
        if not cur.rowcount:return jsonify({"message":"画像が見つかりません。"}),404
        return jsonify({"id":image_id,"updated":True})

    @api_bp.delete("/api/picshelf/images/<int:image_id>")
    def picshelf_delete_image_record(image_id):
        # 元画像は絶対に削除せず、DBレコードと関連付け・キャッシュだけを削除する。
        with _connect() as c:
            row=c.execute("SELECT id FROM images WHERE id=?",(image_id,)).fetchone()
            if row is None:return jsonify({"message":"画像が見つかりません。"}),404
            c.execute("DELETE FROM image_tags WHERE image_id=?",(image_id,))
            c.execute("DELETE FROM images WHERE id=?",(image_id,));c.commit()
        for cached in get_thumbnail_cache_dir().glob(f"{image_id}_*.jpg"):
            try:cached.unlink()
            except OSError:pass
        return jsonify({"id":image_id,"record_deleted":True,"source_file_deleted":False})

    @api_bp.patch("/api/picshelf/images/<int:image_id>/favorite")
    def picshelf_update_favorite(image_id):
        payload=request.get_json(silent=True) or {}
        if not isinstance(payload.get("is_favorite"),bool):return jsonify({"message":"is_favoriteにはtrueまたはfalseを指定してください。"}),400
        with _connect() as c:
            cur=c.execute("UPDATE images SET is_favorite=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(int(payload["is_favorite"]),image_id));c.commit()
        if not cur.rowcount:return jsonify({"message":"画像が見つかりません。"}),404
        return jsonify({"id":image_id,"is_favorite":payload["is_favorite"]})

    @api_bp.get("/api/picshelf/tags")
    def picshelf_list_tags():
        with _connect() as c:
            rows=c.execute("""SELECT t.id,t.name,COUNT(it.image_id) image_count FROM tags t
                LEFT JOIN image_tags it ON it.tag_id=t.id GROUP BY t.id ORDER BY t.name COLLATE NOCASE""").fetchall()
        return jsonify({"items":[dict(r) for r in rows]})

    @api_bp.post("/api/picshelf/tags")
    def picshelf_create_tag():
        payload=request.get_json(silent=True) or {};name=payload.get("name")
        if not isinstance(name,str) or not name.strip() or len(name.strip())>80:return jsonify({"message":"タグ名は1〜80文字で指定してください。"}),400
        try:
            with _connect() as c:
                cur=c.execute("INSERT INTO tags(name) VALUES(?)",(name.strip(),));c.commit()
            return jsonify({"id":cur.lastrowid,"name":name.strip()}),201
        except sqlite3.IntegrityError:return jsonify({"message":"同じ名前のタグが既に存在します。"}),409

    @api_bp.patch("/api/picshelf/tags/<int:tag_id>")
    def picshelf_rename_tag(tag_id):
        payload=request.get_json(silent=True) or {};name=payload.get("name")
        if not isinstance(name,str) or not name.strip() or len(name.strip())>80:return jsonify({"message":"タグ名は1〜80文字で指定してください。"}),400
        try:
            with _connect() as c:
                cur=c.execute("UPDATE tags SET name=? WHERE id=?",(name.strip(),tag_id));c.commit()
            if not cur.rowcount:return jsonify({"message":"タグが見つかりません。"}),404
            return jsonify({"id":tag_id,"name":name.strip()})
        except sqlite3.IntegrityError:return jsonify({"message":"同じ名前のタグが既に存在します。"}),409

    @api_bp.delete("/api/picshelf/tags/<int:tag_id>")
    def picshelf_delete_tag(tag_id):
        with _connect() as c:
            cur=c.execute("DELETE FROM tags WHERE id=?",(tag_id,));c.commit()
        if not cur.rowcount:return jsonify({"message":"タグが見つかりません。"}),404
        return jsonify({"id":tag_id,"deleted":True})

    @api_bp.put("/api/picshelf/images/<int:image_id>/tags")
    def picshelf_set_image_tags(image_id):
        payload=request.get_json(silent=True) or {};ids=payload.get("tag_ids")
        if not isinstance(ids,list) or any(not isinstance(x,int) for x in ids):return jsonify({"message":"tag_idsは整数配列で指定してください。"}),400
        with _connect() as c:
            if not c.execute("SELECT 1 FROM images WHERE id=?",(image_id,)).fetchone():return jsonify({"message":"画像が見つかりません。"}),404
            valid={r[0] for r in c.execute("SELECT id FROM tags WHERE id IN ("+",".join("?" for _ in ids)+")",ids)} if ids else set()
            if valid!=set(ids):return jsonify({"message":"存在しないタグが含まれています。"}),400
            c.execute("DELETE FROM image_tags WHERE image_id=?",(image_id,))
            c.executemany("INSERT INTO image_tags(image_id,tag_id) VALUES(?,?)",[(image_id,x) for x in set(ids)])
            c.commit()
        return jsonify({"id":image_id,"tag_ids":sorted(set(ids))})

    @api_bp.patch("/api/picshelf/images/bulk")
    def picshelf_bulk_update_images():
        payload = request.get_json(silent=True) or {}
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 500 or any(type(x) is not int or x <= 0 for x in ids):
            return jsonify({"message": "idsは1〜500件の正の整数配列で指定してください。"}), 400
        ids = sorted(set(ids))
        has_favorite = "is_favorite" in payload
        has_tags = "tag_ids" in payload
        if not has_favorite and not has_tags:
            return jsonify({"message": "更新する項目を指定してください。"}), 400
        if has_favorite and not isinstance(payload["is_favorite"], bool):
            return jsonify({"message": "is_favoriteは真偽値で指定してください。"}), 400
        tag_ids = payload.get("tag_ids", [])
        tag_mode = payload.get("tag_mode", "add")
        if has_tags and (not isinstance(tag_ids, list) or any(type(x) is not int or x <= 0 for x in tag_ids) or tag_mode not in ("add", "remove", "replace")):
            return jsonify({"message": "タグの指定が不正です。"}), 400
        tag_ids = sorted(set(tag_ids))
        with _connect() as connection:
            placeholders = ",".join("?" for _ in ids)
            found = {row["id"] for row in connection.execute(
                f"SELECT id FROM images WHERE id IN ({placeholders})", ids
            )}
            if found != set(ids):
                return jsonify({"message": "存在しない画像が選択されています。"}), 404
            if has_tags and tag_ids:
                valid = {row["id"] for row in connection.execute(
                    f"SELECT id FROM tags WHERE id IN ({','.join('?' for _ in tag_ids)})", tag_ids
                )}
                if valid != set(tag_ids):
                    return jsonify({"message": "存在しないタグが含まれています。"}), 400
            if has_favorite:
                connection.execute(
                    f"UPDATE images SET is_favorite=?, updated_at=CURRENT_TIMESTAMP WHERE id IN ({placeholders})",
                    [int(payload["is_favorite"]), *ids],
                )
            if has_tags:
                for image_id in ids:
                    if tag_mode == "replace":
                        connection.execute("DELETE FROM image_tags WHERE image_id=?", (image_id,))
                    if tag_mode == "remove":
                        if tag_ids:
                            connection.execute(
                                f"DELETE FROM image_tags WHERE image_id=? AND tag_id IN ({','.join('?' for _ in tag_ids)})",
                                [image_id, *tag_ids],
                            )
                    elif tag_mode == "add" or tag_mode == "replace":
                        connection.executemany(
                            "INSERT OR IGNORE INTO image_tags(image_id,tag_id) VALUES(?,?)",
                            [(image_id, tag_id) for tag_id in tag_ids],
                        )
            connection.commit()
        return jsonify({"updated_count": len(ids), "ids": ids})

    @api_bp.post("/api/picshelf/missing/delete")
    def picshelf_delete_missing_images():
        payload = request.get_json(silent=True) or {}
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 500 or any(type(x) is not int or x <= 0 for x in ids):
            return jsonify({"message": "idsは1〜500件の正の整数配列で指定してください。"}), 400
        ids = sorted(set(ids))
        with _connect() as connection:
            placeholders = ",".join("?" for _ in ids)
            rows = connection.execute(
                f"SELECT id FROM images WHERE file_exists=0 AND id IN ({placeholders})", ids
            ).fetchall()
            delete_ids = [row["id"] for row in rows]
            if delete_ids:
                delete_marks = ",".join("?" for _ in delete_ids)
                connection.execute(f"DELETE FROM image_tags WHERE image_id IN ({delete_marks})", delete_ids)
                connection.execute(f"DELETE FROM images WHERE file_exists=0 AND id IN ({delete_marks})", delete_ids)
                connection.commit()
        cache_dir = get_thumbnail_cache_dir()
        for image_id in delete_ids:
            for cached in cache_dir.glob(f"{image_id}_*.jpg"):
                try:
                    cached.unlink()
                except OSError:
                    pass
        return jsonify({"deleted_count": len(delete_ids), "source_files_deleted": 0})

    @api_bp.get("/api/picshelf/missing")
    def picshelf_missing_images():
        with _connect() as c:
            rows=c.execute("""SELECT i.*,r.name root_name FROM images i JOIN image_roots r ON r.id=i.root_id
                WHERE i.file_exists=0 ORDER BY i.updated_at DESC""").fetchall()
        return jsonify({"items":[_image_payload(r) for r in rows],"total":len(rows)})

    @api_bp.get("/api/picshelf/obsidian/settings")
    def picshelf_obsidian_settings():
        with _connect() as connection:
            row = connection.execute("SELECT value FROM app_settings WHERE key='obsidian_markdown_dir'").fetchone()
        return jsonify({"directory": row["value"] if row else ""})

    @api_bp.put("/api/picshelf/obsidian/settings")
    def picshelf_obsidian_save_settings():
        payload = request.get_json(silent=True) or {}
        directory = payload.get("directory", "")
        if not isinstance(directory, str) or len(directory) > 2000:
            return jsonify({"message": "ディレクトリの指定が不正です。"}), 400
        directory = directory.strip()
        if directory and not Path(directory).expanduser().is_dir():
            return jsonify({"message": "指定したディレクトリにアクセスできません。"}), 400
        with _connect() as connection:
            connection.execute("INSERT INTO app_settings(key,value) VALUES('obsidian_markdown_dir',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(Path(directory).expanduser().resolve()) if directory else "",))
            connection.commit()
        return jsonify({"directory": directory, "saved": True})

    @api_bp.post("/api/picshelf/obsidian/scan")
    def picshelf_obsidian_scan():
        from app.services.picshelf_obsidian import parse_markdown
        with _connect() as connection:
            row = connection.execute("SELECT value FROM app_settings WHERE key='obsidian_markdown_dir'").fetchone()
        configured = row["value"] if row else ""
        if not configured:
            return jsonify({"message": "設定画面でObsidianのMarkdownディレクトリを登録してください。"}), 400
        base = Path(configured).resolve()
        if not base.is_dir():
            return jsonify({"message": "登録されたMarkdownディレクトリにアクセスできません。"}), 400
        items = []
        errors = []
        with _connect() as connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS obsidian_imported_images (
                source_url TEXT PRIMARY KEY, image_id INTEGER NOT NULL,
                markdown_path TEXT NOT NULL, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            imported = {r["source_url"] for r in connection.execute("SELECT o.source_url FROM obsidian_imported_images o JOIN images i ON i.id=o.image_id")}
        for path in base.rglob("*.md"):
            try:
                resolved = path.resolve(strict=True)
                if os.path.commonpath([str(base), str(resolved)]) != str(base) or not resolved.is_file():
                    continue
                parsed = parse_markdown(resolved)
                if not parsed["image_urls"]:
                    continue
                rel = resolved.relative_to(base).as_posix()
                items.append({
                    "id": rel, "path": rel, "title": parsed["title"],
                    "source": parsed["source"], "published": parsed["published"],
                    "created": parsed["created"], "description": parsed["description"],
                    "tags": parsed["tags"], "image_count": len(parsed["image_urls"]),
                    "imported_count": sum(1 for url in parsed["image_urls"] if url in imported),
                    "image_urls": parsed["image_urls"],
                })
            except Exception as exc:
                errors.append({"path": str(path.relative_to(base)), "message": str(exc)})
        items.sort(key=lambda item: item["path"].lower())
        return jsonify({"items": items, "total": len(items), "errors": errors})

    @api_bp.post("/api/picshelf/obsidian/import")
    def picshelf_obsidian_import():
        from app.services.picshelf_obsidian import parse_markdown, download_image
        payload = request.get_json(silent=True) or {}
        selected_paths = payload.get("paths")
        root_id = payload.get("root_id")
        relative_dir = payload.get("relative_dir", "Obsidian-Imports")
        force_reimport = payload.get("force_reimport", False)
        if not isinstance(force_reimport, bool):
            return jsonify({"message": "再ダウンロード設定が不正です。"}), 400
        # 大量のObsidianノートをまとめて取り込めるよう、1回の上限を1000件に拡張する。
        # 無制限にすると誤操作による巨大リクエスト・長時間処理につながるため上限は維持する。
        if not isinstance(selected_paths, list) or not selected_paths or len(selected_paths) > 1000:
            return jsonify({"message": "インポートするMarkdownを1〜1000件選択してください。"}), 400
        try:
            root_id = int(root_id)
            if not isinstance(relative_dir, str) or Path(relative_dir).is_absolute() or ".." in Path(relative_dir).parts:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"message": "保存先の指定が不正です。"}), 400
        with _connect() as connection:
            setting = connection.execute("SELECT value FROM app_settings WHERE key='obsidian_markdown_dir'").fetchone()
            root = connection.execute("SELECT id,path FROM image_roots WHERE id=? AND enabled=1", (root_id,)).fetchone()
            connection.execute("""CREATE TABLE IF NOT EXISTS obsidian_imported_images (
                source_url TEXT PRIMARY KEY, image_id INTEGER NOT NULL,
                markdown_path TEXT NOT NULL, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
        if not setting or not setting["value"] or not root:
            return jsonify({"message": "Obsidianの設定または保存先フォルダを確認してください。"}), 400
        base, root_path = Path(setting["value"]).resolve(), Path(root["path"]).resolve()
        destination = (root_path / relative_dir).resolve()
        if not base.is_dir() or not root_path.is_dir() or os.path.commonpath([str(root_path), str(destination)]) != str(root_path):
            return jsonify({"message": "Markdownまたは保存先ディレクトリにアクセスできません。"}), 400
        destination.mkdir(parents=True, exist_ok=True)
        results = []
        for rel in selected_paths:
            try:
                if not isinstance(rel, str) or Path(rel).is_absolute() or ".." in Path(rel).parts:
                    raise ValueError("Markdownパスが不正です。")
                markdown_path = (base / rel).resolve(strict=True)
                if os.path.commonpath([str(base), str(markdown_path)]) != str(base) or markdown_path.suffix.lower() != ".md":
                    raise ValueError("Markdownパスが不正です。")
                metadata = parse_markdown(markdown_path)
                post_dir = destination / re.sub(r"[^\w .()-]", "_", markdown_path.stem)[:100]
                post_dir.mkdir(parents=True, exist_ok=True)
                post_dir = post_dir.resolve()
                if os.path.commonpath([str(root_path), str(post_dir)]) != str(root_path):
                    raise ValueError("保存先ディレクトリが不正です。")
                imported_count, failed = 0, []
                for index, url in enumerate(metadata["image_urls"], 1):
                    with _connect() as connection:
                        existing = connection.execute("SELECT o.image_id FROM obsidian_imported_images o JOIN images i ON i.id=o.image_id WHERE o.source_url=?", (url,)).fetchone()
                        if not existing:
                            connection.execute("DELETE FROM obsidian_imported_images WHERE source_url=?", (url,))
                            connection.commit()
                    if existing and not force_reimport:
                        # 取得済み画像も、Markdown側のタグを再適用する。
                        # 画像ファイルの再ダウンロードは行わない。
                        with _connect() as connection:
                            _apply_obsidian_tags(connection, existing["image_id"], metadata["tags"])
                            connection.commit()
                        imported_count += 1
                        continue
                    suffix = ".jpg"
                    match = re.search(r"(?:format=)(jpg|jpeg|png|gif|webp)", url, re.I)
                    if match:
                        suffix = "." + match.group(1).lower().replace("jpeg", "jpg")
                    filename = f"image_{index:03d}{suffix}"
                    target = post_dir / filename
                    temp = post_dir / ("." + uuid.uuid4().hex + ".download")
                    target_created = False
                    try:
                        size = download_image(url, temp)
                        with Image.open(temp) as image:
                            width, height = image.size
                            image.verify()
                        # ファイルだけでなくDB上の登録済みパスも確認する。
                        # 元ファイルが外部削除されてDBレコードだけ残っている場合も、
                        # 再インポートで同じUNIQUEキーを使わないようにする。
                        counter = 0
                        while True:
                            if counter == 0:
                                candidate = post_dir / f"image_{index:03d}{suffix}"
                            else:
                                candidate = post_dir / f"image_{index:03d}_{counter}{suffix}"
                            relative_candidate = candidate.relative_to(root_path).as_posix()
                            with _connect() as connection:
                                registered = connection.execute(
                                    "SELECT 1 FROM images WHERE root_id=? AND relative_path=?",
                                    (root_id, relative_candidate),
                                ).fetchone()
                            if not candidate.exists() and not registered:
                                target = candidate
                                break
                            counter += 1
                        with temp.open("rb") as source, target.open("xb") as output:
                            target_created = True
                            shutil.copyfileobj(source, output)
                        stat = target.stat()
                        relative = target.relative_to(root_path).as_posix()
                        with _connect() as connection:
                            cursor = connection.execute("""INSERT INTO images
                                (root_id,relative_path,filename,title,description,mime_type,file_size,file_modified_at,width,height,file_exists)
                                VALUES (?,?,?,?,?,?,?,?,?,?,1)""",
                                (root_id, relative, target.name, metadata["title"],
                                 f"{metadata['description']}\nSource: {metadata['source']}\nPublished: {metadata['published']}\nCreated: {metadata['created']}",
                                 mimetypes.guess_type(target.name)[0] or "image/jpeg", size, stat.st_mtime, width, height))
                            image_id = cursor.lastrowid
                            connection.execute("""INSERT INTO obsidian_imported_images(source_url,image_id,markdown_path)
                                VALUES(?,?,?) ON CONFLICT(source_url) DO UPDATE SET
                                image_id=excluded.image_id, markdown_path=excluded.markdown_path,
                                imported_at=CURRENT_TIMESTAMP""", (url,image_id,rel))
                            _apply_obsidian_tags(connection, image_id, metadata["tags"])
                            connection.commit()
                        imported_count += 1
                    except Exception as exc:
                        if target_created:
                            target.unlink(missing_ok=True)
                        failed.append({"url": url, "message": str(exc)})
                    finally:
                        temp.unlink(missing_ok=True)
                results.append({"path": rel, "title": metadata["title"], "imported_count": imported_count, "failed": failed})
            except Exception as exc:
                results.append({"path": str(rel), "imported_count": 0, "failed": [{"message": str(exc)}]})
        return jsonify({"results": results}), 200

    @api_bp.get("/api/picshelf/settings")
    def picshelf_settings():
        return jsonify({"max_upload_bytes":MAX_UPLOAD_BYTES,"upload_subdirectory":"PicShelf-Uploads",
            "supported_extensions":sorted(SUPPORTED_EXTENSIONS),"thumbnail_size":[480,360],
            "database_path":str(get_picshelf_db_path()),"cache_directory":str(get_thumbnail_cache_dir())})

    @api_bp.post("/api/picshelf/upload")
    def picshelf_upload():
        if request.content_length and request.content_length > MAX_UPLOAD_BYTES * 20 + 2 * 1024 * 1024:
            return jsonify({"message": "アップロード合計サイズの上限を超えています。"}), 413

        root_id = request.form.get("root_id", type=int)
        relative_dir = (request.form.get("relative_dir") or "PicShelf-Uploads").strip()
        uploaded_files = request.files.getlist("files") or request.files.getlist("file")
        uploaded_files = [item for item in uploaded_files if item and item.filename]
        if not root_id or not uploaded_files:
            return jsonify({"message": "保存先と画像ファイルを指定してください。"}), 400
        if len(uploaded_files) > 20:
            return jsonify({"message": "一度にアップロードできるのは20ファイルまでです。"}), 400

        with _connect() as connection:
            root = connection.execute(
                "SELECT id, path, name FROM image_roots WHERE id = ? AND enabled = 1",
                (root_id,),
            ).fetchone()
        if root is None:
            return jsonify({"message": "保存先フォルダが見つかりません。"}), 404

        root_path = Path(root["path"]).resolve()
        if not root_path.is_dir():
            return jsonify({"message": "保存先フォルダにアクセスできません。"}), 400
        try:
            # 絶対パス・親ディレクトリ参照・シンボリックリンクによる脱出を拒否する。
            relative_path = Path(relative_dir) if relative_dir else Path(".")
            if relative_path.is_absolute() or ".." in relative_path.parts:
                raise ValueError
            destination = (root_path / relative_path).resolve()
            if os.path.commonpath([str(root_path), str(destination)]) != str(root_path):
                raise ValueError
            if destination.exists() and not destination.is_dir():
                raise ValueError
            destination.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError):
            return jsonify({"message": "アップロード先ディレクトリが不正です。"}), 400

        results = []
        total_size = 0
        for uploaded in uploaded_files:
            original_name = Path(uploaded.filename).name
            suffix = Path(original_name).suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                results.append({"filename": original_name, "success": False, "message": "対応していない画像形式です。"})
                continue

            stem = re.sub(r"[^\w .()-]", "_", Path(original_name).stem).strip(" .")[:120] or "image"
            target = destination / f"{stem}{suffix}"
            counter = 1
            while target.exists():
                target = destination / f"{stem}_{counter}{suffix}"
                counter += 1

            temp = destination / f".{uuid.uuid4().hex}.upload"
            target_created = False
            try:
                size = 0
                with temp.open("xb") as output:
                    while True:
                        chunk = uploaded.stream.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        total_size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise ValueError("ファイルサイズが上限を超えています。")
                        if total_size > MAX_UPLOAD_BYTES * 20:
                            raise ValueError("合計アップロードサイズが上限を超えています。")
                        output.write(chunk)

                with Image.open(temp) as image:
                    width, height = image.size
                    image.verify()

                # 既存ファイルを上書きしない。競合時は別名に切り替える。
                while True:
                    try:
                        with target.open("xb") as output:
                            target_created = True
                            with temp.open("rb") as source:
                                shutil.copyfileobj(source, output)
                        break
                    except FileExistsError:
                        counter += 1
                        target = destination / f"{stem}_{counter}{suffix}"

                stat = target.stat()
                mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                relative = target.relative_to(root_path).as_posix()
                with _connect() as connection:
                    cursor = connection.execute(
                        """INSERT INTO images
                        (root_id, relative_path, filename, mime_type, file_size,
                         file_modified_at, width, height, file_exists)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                        (root_id, relative, target.name, mime, stat.st_size,
                         stat.st_mtime, width, height),
                    )
                    connection.commit()
                    results.append({
                        "id": cursor.lastrowid, "filename": target.name,
                        "relative_path": relative, "success": True,
                    })
            except (OSError, ValueError) as exc:
                if target_created:
                    target.unlink(missing_ok=True)
                results.append({"filename": original_name, "success": False, "message": str(exc)})
            except Exception:
                if target_created:
                    target.unlink(missing_ok=True)
                results.append({"filename": original_name, "success": False, "message": "アップロードに失敗しました。"})
            finally:
                temp.unlink(missing_ok=True)

        succeeded = sum(1 for item in results if item["success"])
        status_code = 201 if succeeded == len(results) else (207 if succeeded else 400)
        return jsonify({
            "uploaded_count": succeeded,
            "failed_count": len(results) - succeeded,
            "results": results,
        }), status_code

    @api_bp.get("/api/picshelf/images/<int:image_id>/file")
    def picshelf_image_file(image_id):
        try:
            with _connect() as c:
                row=c.execute("""SELECT i.relative_path,i.file_exists,r.path root_path FROM images i
                    JOIN image_roots r ON r.id=i.root_id WHERE i.id=?""",(image_id,)).fetchone()
            if row is None or not row["file_exists"]:return jsonify({"message":"画像が見つかりません。"}),404
            return send_file(_safe_image_path(row["root_path"],row["relative_path"]),conditional=True)
        except (OSError,ValueError):return jsonify({"message":"画像ファイルを読み込めません。"}),404

    @api_bp.get("/api/picshelf/images/<int:image_id>/thumbnail")
    def picshelf_image_thumbnail(image_id):
        try:
            with _connect() as c:
                row=c.execute("""SELECT i.relative_path,i.file_exists,i.file_size,i.file_modified_at,r.path root_path
                    FROM images i JOIN image_roots r ON r.id=i.root_id WHERE i.id=?""",(image_id,)).fetchone()
            if row is None or not row["file_exists"]:return jsonify({"message":"画像が見つかりません。"}),404
            source=_safe_image_path(row["root_path"],row["relative_path"])
            path=get_thumbnail_path(image_id,source,row["file_size"],row["file_modified_at"])
            response=send_file(path,mimetype="image/jpeg",conditional=True,max_age=86400)
            response.headers["X-Content-Type-Options"]="nosniff"
            return response
        except (OSError,ValueError):return jsonify({"message":"サムネイルを生成・読み込みできません。"}),404
        except Exception:return jsonify({"message":"サムネイルの処理に失敗しました。"}),500
