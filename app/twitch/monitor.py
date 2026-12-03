"""Twitch channel registration and periodic live-state monitoring."""

import logging
import re
import webbrowser
from datetime import datetime, timezone

from app.models import db, TwitchChannel, TwitchMonitorConfig, TwitchStreamState
from app.twitch.client import TwitchAPIClient, TwitchAPIError, get_twitch_client

logger = logging.getLogger(__name__)
TWITCH_LOGIN_PATTERN = re.compile(r"^[a-zA-Z0-9_]{1,25}$")


def normalize_twitch_login(value):
    if not isinstance(value, str):
        raise ValueError("TwitchチャンネルURLまたはログイン名を指定してください。")
    value = value.strip()
    if value.startswith(("https://", "http://")):
        match = re.fullmatch(r"https?://(?:www\.)?twitch\.tv/([a-zA-Z0-9_]{1,25})/?", value, re.IGNORECASE)
        if not match:
            raise ValueError("有効なTwitchチャンネルURLを指定してください。")
        value = match.group(1)
    if not TWITCH_LOGIN_PATTERN.fullmatch(value):
        raise ValueError("有効なTwitchログイン名を指定してください。")
    return value.lower()


def register_twitch_channel(channel_url_or_login, client=None):
    login = normalize_twitch_login(channel_url_or_login)
    client = client or get_twitch_client()
    user = client.get_user_by_login(login)
    if not user:
        raise ValueError("指定されたTwitchチャンネルが見つかりません。")

    user_id = str(user["id"])
    channel = TwitchChannel.query.filter_by(twitch_user_id=user_id).first()
    if channel is None:
        channel = TwitchChannel(twitch_user_id=user_id, user_login=user["login"])
        db.session.add(channel)

    channel.user_login = user["login"]
    channel.channel_url = f"https://www.twitch.tv/{user['login']}"
    db.session.commit()
    return channel


def _get_monitor_config():
    config = db.session.get(TwitchMonitorConfig, 1)
    if config is None:
        config = TwitchMonitorConfig(id=1, enabled=True, baseline_pending=True)
        db.session.add(config)
        db.session.commit()
    return config


def monitor_twitch_streams(client=None, open_browser=True):
    """Update live states; the first pass after activation only establishes a baseline."""
    config = _get_monitor_config()
    if not config.enabled:
        return {"enabled": False, "checked": 0, "started": 0}

    channels = TwitchChannel.query.filter_by(is_monitoring=True).all()
    if not channels:
        config.baseline_pending = False
        db.session.commit()
        return {"enabled": True, "checked": 0, "started": 0}

    client = client or get_twitch_client()
    try:
        user_ids = [channel.twitch_user_id for channel in channels]
        streams = []
        for offset in range(0, len(user_ids), 100):
            streams.extend(client.get_streams(user_ids[offset:offset + 100]))
    except TwitchAPIError:
        logger.exception("Twitch配信状況の取得に失敗しました。前回の状態を維持します。")
        raise

    streams_by_user_id = {str(stream["user_id"]): stream for stream in streams}
    now = datetime.now(timezone.utc).isoformat()
    baseline = config.baseline_pending
    started_count = 0

    for channel in channels:
        stream = streams_by_user_id.get(channel.twitch_user_id)
        state = TwitchStreamState.query.filter_by(
            twitch_user_id=channel.twitch_user_id
        ).first()
        is_first_observation = state is None
        if state is None:
            state = TwitchStreamState(twitch_user_id=channel.twitch_user_id)
            db.session.add(state)

        if stream:
            current_stream_id = str(stream["id"])
            state.is_live = True
            state.stream_id = current_stream_id
            state.title = stream.get("title", "")
            state.game_name = stream.get("game_name", "")
            state.started_at = stream.get("started_at")
            state.thumbnail_url = stream.get("thumbnail_url", "")
            state.stream_url = f"https://www.twitch.tv/{channel.user_login}"

            # The first observation after startup/resume, or after adding a channel,
            # establishes a baseline and must never launch an already-live stream.
            if baseline or channel.baseline_pending or is_first_observation or not channel.auto_open:
                state.last_processed_stream_id = current_stream_id
            elif state.last_processed_stream_id != current_stream_id:
                try:
                    opened = webbrowser.open(state.stream_url, new=2) if open_browser else True
                except Exception:
                    logger.exception("Twitch配信URLを開けませんでした: %s", state.stream_url)
                    opened = False
                if opened:
                    state.last_opened_stream_id = current_stream_id
                    state.last_processed_stream_id = current_stream_id
                    started_count += 1
        else:
            state.is_live = False
            state.stream_id = None
            state.title = None
            state.game_name = None
            state.started_at = None
            state.thumbnail_url = None
            state.stream_url = None

        state.detected_at = now
        channel.baseline_pending = False

    config.baseline_pending = False
    db.session.commit()
    return {"enabled": True, "checked": len(channels), "started": started_count, "baseline": baseline}


def serialize_twitch_channel(channel):
    state = TwitchStreamState.query.filter_by(
        twitch_user_id=channel.twitch_user_id
    ).first()
    return {
        "twitch_user_id": channel.twitch_user_id,
        "user_login": channel.user_login,
        "channel_url": channel.channel_url,
        "is_monitoring": channel.is_monitoring,
        "baseline_pending": channel.baseline_pending,
        "auto_open": channel.auto_open,
        "state": state.to_dict() if state else None,
    }


def set_twitch_monitor_enabled(enabled):
    config = _get_monitor_config()
    enabled = bool(enabled)
    if enabled and not config.enabled:
        config.baseline_pending = True
    config.enabled = enabled
    db.session.commit()
    return config
