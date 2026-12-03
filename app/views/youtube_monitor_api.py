"""YouTube channel and stream-monitor API routes."""

from flask import request

from app.models import db, YoutubeChannel, YoutubeStreamState
from app.youtube.monitor import (
    register_youtube_channel,
    serialize_youtube_channel,
    set_youtube_monitor_enabled,
)
from app.utils.api_response import error, success


def register_youtube_monitor_routes(api_bp):
    @api_bp.route("/api/youtube/monitor/channels", methods=["GET", "POST"])
    def manage_youtube_monitor_channels():
        if request.method == "GET":
            channels = YoutubeChannel.query.order_by(YoutubeChannel.channel_name.asc()).all()
            return success([serialize_youtube_channel(channel) for channel in channels])

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)
        try:
            channel = register_youtube_channel(data.get("channel_url"))
            return success(
                serialize_youtube_channel(channel),
                "YouTubeチャンネルを登録しました。",
                201,
            )
        except ValueError as exc:
            db.session.rollback()
            return error(str(exc), 400)
        except Exception as exc:
            db.session.rollback()
            return error(f"YouTubeチャンネルの登録に失敗しました: {exc}", 502)

    @api_bp.route("/api/youtube/monitor/channels/<channel_id>", methods=["PUT", "DELETE"])
    def update_or_delete_youtube_monitor_channel(channel_id):
        channel = db.session.get(YoutubeChannel, channel_id)
        if channel is None:
            return error("YouTubeチャンネルが見つかりません。", 404)

        if request.method == "DELETE":
            state = db.session.get(YoutubeStreamState, channel_id)
            if state:
                db.session.delete(state)
            db.session.delete(channel)
            db.session.commit()
            return success(message="YouTubeチャンネルを削除しました。")

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)
        for key in ("is_monitoring", "auto_open"):
            if key in data and not isinstance(data[key], bool):
                return error(f"{key}はbooleanで指定してください。", 400)

        if data.get("is_monitoring") is True and not channel.is_monitoring:
            channel.baseline_pending = True
        for key in ("is_monitoring", "auto_open"):
            if key in data:
                setattr(channel, key, data[key])
        db.session.commit()
        return success(serialize_youtube_channel(channel), "YouTubeチャンネル設定を更新しました。")

    @api_bp.route("/api/youtube/monitor/status", methods=["GET"])
    def get_youtube_monitor_status():
        from app.models import YoutubeMonitorConfig

        config = db.session.get(YoutubeMonitorConfig, 1)
        if config is None:
            config = YoutubeMonitorConfig(id=1, enabled=True, baseline_pending=True)
            db.session.add(config)
            db.session.commit()
        return success({
            "enabled": config.enabled,
            "interval_seconds": 300,
            "baseline_pending": config.baseline_pending,
            "channels": YoutubeChannel.query.filter_by(is_monitoring=True).count(),
        })

    @api_bp.route("/api/youtube/monitor/start", methods=["POST"])
    def start_youtube_monitor():
        config = set_youtube_monitor_enabled(True)
        return success({
            "enabled": config.enabled,
            "baseline_pending": config.baseline_pending,
            "interval_seconds": 300,
        }, "YouTube監視を再開しました。次回の確認は初回確認として扱います。")

    @api_bp.route("/api/youtube/monitor/stop", methods=["POST"])
    def stop_youtube_monitor():
        config = set_youtube_monitor_enabled(False)
        return success({"enabled": config.enabled}, "YouTube監視を停止しました。")
