"""Twitch channel and stream-monitor API routes."""

import traceback

from flask import request

from app.models import db, TwitchChannel, TwitchMonitorConfig, TwitchStreamState
from app.twitch.client import TwitchAPIError
from app.twitch.monitor import (
    _get_monitor_config,
    register_twitch_channel,
    serialize_twitch_channel,
    set_twitch_monitor_enabled,
)
from app.utils.api_response import error, success


def register_twitch_routes(api_bp):
    @api_bp.route("/api/twitch/channels", methods=["GET", "POST"])
    def manage_twitch_channels():
        if request.method == "GET":
            channels = TwitchChannel.query.order_by(TwitchChannel.user_login.asc()).all()
            return success([serialize_twitch_channel(channel) for channel in channels])

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)
        channel_value = data.get("channel_url") or data.get("user_login")
        try:
            channel = register_twitch_channel(channel_value)
            return success(serialize_twitch_channel(channel), "Twitchチャンネルを登録しました。", 201)
        except ValueError as exc:
            db.session.rollback()
            return error(str(exc), 400)
        except TwitchAPIError as exc:
            db.session.rollback()
            return error(str(exc), 502)
        except Exception as exc:
            db.session.rollback()
            traceback.print_exc()
            return error(f"Twitchチャンネルの登録に失敗しました: {exc}", 500)

    @api_bp.route("/api/twitch/channels/<twitch_user_id>", methods=["PUT", "DELETE"])
    def update_or_delete_twitch_channel(twitch_user_id):
        channel = db.session.get(TwitchChannel, twitch_user_id)
        if channel is None:
            return error("Twitchチャンネルが見つかりません。", 404)

        if request.method == "DELETE":
            state = db.session.get(TwitchStreamState, twitch_user_id)
            if state:
                db.session.delete(state)
            db.session.delete(channel)
            db.session.commit()
            return success(message="Twitchチャンネルを削除しました。")

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSONオブジェクトでリクエストしてください。", 400)

        for key in ("is_monitoring", "auto_open"):
            if key in data and not isinstance(data[key], bool):
                return error(f"{key}はbooleanで指定してください。", 400)

        try:
            if "channel_url" in data or "user_login" in data:
                value = data.get("channel_url") or data.get("user_login")
                replacement = register_twitch_channel(value)
                if replacement.twitch_user_id != twitch_user_id:
                    replacement.is_monitoring = channel.is_monitoring
                    replacement.auto_open = channel.auto_open
                    old_state = db.session.get(TwitchStreamState, twitch_user_id)
                    if old_state:
                        db.session.delete(old_state)
                    db.session.delete(channel)
                    channel = replacement

            if data.get("is_monitoring") is True and not channel.is_monitoring:
                channel.baseline_pending = True

            for key in ("is_monitoring", "auto_open"):
                if key in data:
                    setattr(channel, key, data[key])

            db.session.commit()
            return success(serialize_twitch_channel(channel), "Twitchチャンネル設定を更新しました。")
        except ValueError as exc:
            db.session.rollback()
            return error(str(exc), 400)
        except TwitchAPIError as exc:
            db.session.rollback()
            return error(str(exc), 502)
        except Exception as exc:
            db.session.rollback()
            traceback.print_exc()
            return error(f"Twitchチャンネル設定の更新に失敗しました: {exc}", 500)

    @api_bp.route("/api/twitch/monitor/status", methods=["GET"])
    def get_twitch_monitor_status():
        config = _get_monitor_config()
        return success({
            "enabled": config.enabled,
            "interval_seconds": 300,
            "baseline_pending": config.baseline_pending,
            "channels": TwitchChannel.query.filter_by(is_monitoring=True).count(),
        })

    @api_bp.route("/api/twitch/monitor/start", methods=["POST"])
    def start_twitch_monitor():
        config = set_twitch_monitor_enabled(True)
        return success({
            "enabled": config.enabled,
            "baseline_pending": config.baseline_pending,
            "interval_seconds": 300,
        }, "Twitch監視を再開しました。次回の確認は初回確認として扱います。")

    @api_bp.route("/api/twitch/monitor/stop", methods=["POST"])
    def stop_twitch_monitor():
        config = set_twitch_monitor_enabled(False)
        return success({"enabled": config.enabled}, "Twitch監視を停止しました。")
