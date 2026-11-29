"""VTuber master-data API routes."""

from flask import abort

from app.utils.api_response import error, success
from app.vtuber.csv_service import load_vtubers


def _get_vtubers():
    try:
        return load_vtubers(), None
    except FileNotFoundError as exc:
        return None, error(str(exc), 503)
    except (OSError, UnicodeError, ValueError) as exc:
        return None, error(f"VTuber CSVの読み込みに失敗しました: {exc}", 500)


def register_vtuber_routes(api_bp):
    """Register VTuber routes on the shared API blueprint."""

    @api_bp.route("/api/vtubers", methods=["GET"])
    def get_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success([item for item in records if item["enabled"]])

    @api_bp.route("/api/vtubers/all", methods=["GET"])
    def get_all_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success(records)

    @api_bp.route("/api/vtubers/favorites", methods=["GET"])
    def get_favorite_vtubers():
        records, failure = _get_vtubers()
        if failure:
            return failure
        return success([
            item for item in records if item["enabled"] and item["favorite"]
        ])

    @api_bp.route("/api/vtubers/<int:vtuber_id>", methods=["GET"])
    def get_vtuber(vtuber_id):
        records, failure = _get_vtubers()
        if failure:
            return failure
        vtuber = next((item for item in records if item["id"] == vtuber_id), None)
        if vtuber is None:
            return error("VTuber not found", 404)
        return success(vtuber)
