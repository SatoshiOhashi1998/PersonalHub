"""PicShelf API endpoints."""
from flask import Blueprint, jsonify

from app.services.picshelf_db import (
    get_image_roots,
    get_picshelf_db_path,
    init_picshelf_database,
)


def register_picshelf_routes(api_bp: Blueprint):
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
            # 内部パスや例外詳細はAPIレスポンスに含めない。
            return jsonify({
                "status": "error",
                "service": "PicShelf",
                "message": "PicShelfの初期化に失敗しました。",
            }), 500
