"""PicShelf API endpoints: library, metadata, tags, upload and scan management."""
import mimetypes
import os
import re
import sqlite3
import uuid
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
                "database": {"configured": True, "available": db_path.is_file(), "path": str(db_path)},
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

    @api_bp.get("/api/picshelf/missing")
    def picshelf_missing_images():
        with _connect() as c:
            rows=c.execute("""SELECT i.*,r.name root_name FROM images i JOIN image_roots r ON r.id=i.root_id
                WHERE i.file_exists=0 ORDER BY i.updated_at DESC""").fetchall()
        return jsonify({"items":[_image_payload(r) for r in rows],"total":len(rows)})

    @api_bp.get("/api/picshelf/settings")
    def picshelf_settings():
        return jsonify({"max_upload_bytes":MAX_UPLOAD_BYTES,"upload_subdirectory":"PicShelf-Uploads",
            "supported_extensions":sorted(SUPPORTED_EXTENSIONS),"thumbnail_size":[480,360],
            "database_path":str(get_picshelf_db_path()),"cache_directory":str(get_thumbnail_cache_dir())})

    @api_bp.post("/api/picshelf/upload")
    def picshelf_upload():
        if request.content_length and request.content_length > MAX_UPLOAD_BYTES + 1024 * 1024:
            return jsonify({"message":"アップロード上限を超えています。"}),413
        root_id=request.form.get("root_id",type=int)
        uploaded=request.files.get("file")
        if not root_id or not uploaded or not uploaded.filename:return jsonify({"message":"保存先とファイルを指定してください。"}),400
        original_name=Path(uploaded.filename).name
        suffix=Path(original_name).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:return jsonify({"message":"対応していない画像形式です。"}),400
        with _connect() as c:
            root=c.execute("SELECT id,path,name FROM image_roots WHERE id=? AND enabled=1",(root_id,)).fetchone()
        if root is None:return jsonify({"message":"保存先フォルダが見つかりません。"}),404
        root_path=Path(root["path"]).resolve()
        if not root_path.is_dir():return jsonify({"message":"保存先フォルダにアクセスできません。"}),400
        upload_dir=(root_path/"PicShelf-Uploads").resolve()
        if os.path.commonpath([str(root_path),str(upload_dir)])!=str(root_path):return jsonify({"message":"保存先が不正です。"}),400
        upload_dir.mkdir(parents=True,exist_ok=True)
        stem=re.sub(r"[^\w .()-]","_",Path(original_name).stem).strip(" .")[:120] or "image"
        target=upload_dir/f"{stem}{suffix}"
        counter=1
        while target.exists():
            target=upload_dir/f"{stem}_{counter}{suffix}";counter+=1
        temp=upload_dir/f".{uuid.uuid4().hex}.upload"
        size=0
        try:
            with temp.open("xb") as out:
                while True:
                    chunk=uploaded.stream.read(1024*1024)
                    if not chunk:break
                    size+=len(chunk)
                    if size>MAX_UPLOAD_BYTES:raise ValueError("アップロード上限を超えています。")
                    out.write(chunk)
            with Image.open(temp) as im:
                width, height = im.size
                im.verify()
            os.replace(temp,target)
            stat=target.stat()
            mime=mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            with _connect() as c:
                relative=target.relative_to(root_path).as_posix()
                cur=c.execute("""INSERT INTO images(root_id,relative_path,filename,mime_type,file_size,file_modified_at,width,height,file_exists)
                    VALUES(?,?,?,?,?,?,?,?,1)""",(root_id,relative,target.name,mime,stat.st_size,stat.st_mtime,width,height))
                c.commit();image_id=cur.lastrowid
            return jsonify({"id":image_id,"filename":target.name,"relative_path":relative}),201
        except ValueError as exc:
            return jsonify({"message":str(exc)}),413 if "上限" in str(exc) else 400
        except Exception:
            try:target.unlink(missing_ok=True)
            except Exception:pass
            return jsonify({"message":"画像のアップロードに失敗しました。"}),400
        finally:
            temp.unlink(missing_ok=True)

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
