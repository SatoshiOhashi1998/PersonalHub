"""YouTube live-stream monitoring backed by yt-dlp."""

import logging
import re
import webbrowser
from datetime import datetime, timezone
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError, UserNotLive

from app.models import (
    db,
    YoutubeChannel,
    YoutubeMonitorConfig,
    YoutubeStreamState,
)

logger = logging.getLogger(__name__)
CHANNEL_ID_PATTERN = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
ALLOWED_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}


def _is_expected_non_live_message(message):
    """Return True for normal YouTube states that are not monitoring failures."""
    message = str(message).lower()
    return any(
        phrase in message
        for phrase in (
            "this live event will begin in",
            "will begin in",
            "the channel is not currently live",
            "not currently live",
            "does not have a live stream",
            "no live stream",
            "no live videos",
        )
    )


class _YtDlpLogger:
    """Forward yt-dlp diagnostics while suppressing expected offline/upcoming states."""

    def debug(self, message):
        logger.debug("%s", message)

    def warning(self, message):
        if not _is_expected_non_live_message(message):
            logger.warning("%s", message)

    def error(self, message):
        if not _is_expected_non_live_message(message):
            logger.error("%s", message)


def _ydl_options(*, flat=False):
    return {
        "quiet": True,
        "no_warnings": True,
        "logger": _YtDlpLogger(),
        "skip_download": True,
        "extract_flat": flat,
        "playlistend": 1 if flat else None,
        "socket_timeout": 20,
        "retries": 1,
        "extractor_retries": 1,
        "noplaylist": False,
    }


def _extract_info(url, *, flat=False):
    options = _ydl_options(flat=flat)
    options = {key: value for key, value in options.items() if value is not None}
    with yt_dlp.YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=False)


def normalize_youtube_channel_url(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("YouTubeチャンネルURLを指定してください。")
    value = value.strip()
    if CHANNEL_ID_PATTERN.fullmatch(value):
        return f"https://www.youtube.com/channel/{value}"
    if not value.startswith(("https://", "http://")):
        value = f"https://www.youtube.com/{value.lstrip('/')}"
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise ValueError("YouTubeのチャンネルURLを指定してください。")
    path = parsed.path.rstrip("/")
    if not (
        path.startswith("/@")
        or re.fullmatch(r"/channel/UC[A-Za-z0-9_-]{22}", path)
        or re.fullmatch(r"/(?:c|user)/[A-Za-z0-9._-]+", path)
    ):
        raise ValueError("チャンネルURL（@ハンドルまたは/channel/ID形式）を指定してください。")
    return f"https://www.youtube.com{path}"


def resolve_youtube_channel(channel_url, *, extractor=None):
    normalized_url = normalize_youtube_channel_url(channel_url)
    direct_match = re.fullmatch(
        r"https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})",
        normalized_url,
    )
    info = None
    if direct_match:
        channel_id = direct_match.group(1)
        try:
            info = (extractor or _extract_info)(normalized_url, flat=True)
        except Exception:
            # A syntactically valid channel ID remains registrable even if metadata
            # lookup is temporarily unavailable.
            logger.warning("YouTubeチャンネル情報の取得に失敗しました: %s", normalized_url, exc_info=True)
    else:
        try:
            info = (extractor or _extract_info)(normalized_url, flat=True)
        except Exception as exc:
            raise ValueError(f"YouTubeチャンネルを解決できませんでした: {exc}") from exc
        channel_id = (info or {}).get("channel_id") or (info or {}).get("id")
        if not isinstance(channel_id, str) or not CHANNEL_ID_PATTERN.fullmatch(channel_id):
            entries = (info or {}).get("entries") or []
            for entry in entries:
                candidate = entry.get("channel_id") or entry.get("uploader_id")
                if isinstance(candidate, str) and CHANNEL_ID_PATTERN.fullmatch(candidate):
                    channel_id = candidate
                    break
            else:
                raise ValueError("チャンネルIDを取得できませんでした。チャンネルURLを確認してください。")

    channel_name = (
        (info or {}).get("channel")
        or (info or {}).get("uploader")
        or (info or {}).get("title")
        or channel_id
    )
    canonical_url = f"https://www.youtube.com/channel/{channel_id}"
    return channel_id, str(channel_name), canonical_url


def register_youtube_channel(channel_url, *, extractor=None):
    channel_id, channel_name, canonical_url = resolve_youtube_channel(
        channel_url,
        extractor=extractor,
    )
    channel = db.session.get(YoutubeChannel, channel_id)
    if channel is None:
        channel = YoutubeChannel(
            channel_id=channel_id,
            channel_name=channel_name,
            channel_url=canonical_url,
            is_monitoring=True,
            auto_open=True,
            baseline_pending=True,
        )
        db.session.add(channel)
    else:
        channel.channel_name = channel_name
        channel.channel_url = canonical_url
    db.session.commit()
    return channel


def _get_monitor_config():
    config = db.session.get(YoutubeMonitorConfig, 1)
    if config is None:
        config = YoutubeMonitorConfig(id=1, enabled=True, baseline_pending=True)
        db.session.add(config)
        db.session.commit()
    return config


def _find_live_entry(info):
    if not isinstance(info, dict):
        return None
    entries = info.get("entries")
    if entries is not None:
        for entry in entries:
            if isinstance(entry, dict) and (
                entry.get("live_status") == "is_live" or entry.get("is_live") is True
            ):
                return entry
        return None
    if info.get("live_status") == "is_live" or info.get("is_live") is True:
        return info
    return None


def _fetch_live_stream(channel, *, extractor=None):
    url = f"{channel.channel_url}/live"
    try:
        info = (extractor or _extract_info)(url, flat=False)
    except (DownloadError, UserNotLive) as exc:
        if isinstance(exc, UserNotLive):
            return None
        # Upcoming premieres/events and channels without an active broadcast
        # are expected offline states, not monitoring failures. The custom
        # yt-dlp logger applies the same filter to its stderr-style diagnostics.
        if _is_expected_non_live_message(exc):
            return None
        raise
    live = _find_live_entry(info)
    if live is None:
        return None
    stream_id = live.get("id") or live.get("url")
    if not stream_id:
        raise RuntimeError("配信動画IDを取得できませんでした。")
    thumbnails = live.get("thumbnails") or []
    thumbnail_url = live.get("thumbnail")
    if not thumbnail_url and thumbnails:
        thumbnail_url = thumbnails[-1].get("url")

    started_at = live.get("release_timestamp") or live.get("timestamp")
    if isinstance(started_at, (int, float)):
        started_at = datetime.fromtimestamp(started_at, timezone.utc).isoformat()

    return {
        "stream_id": str(stream_id),
        "title": live.get("title") or "",
        "thumbnail_url": thumbnail_url,
        "stream_url": f"http://localhost:5000/react/MediaPlayer/watch?v={stream_id}&type=youtube",
        "started_at": started_at,
    }


def prepare_youtube_monitor_startup():
    """Treat the first successful observation after every app start as baseline."""
    config = _get_monitor_config()
    config.baseline_pending = True
    for channel in YoutubeChannel.query.all():
        channel.baseline_pending = True
    db.session.commit()


def monitor_youtube_streams(*, extractor=None, open_browser=True):
    config = _get_monitor_config()
    if not config.enabled:
        return {"enabled": False, "checked": 0, "started": 0, "errors": 0}

    channels = YoutubeChannel.query.filter_by(is_monitoring=True).order_by(
        YoutubeChannel.channel_name.asc()
    ).all()
    if not channels:
        config.baseline_pending = False
        db.session.commit()
        return {"enabled": True, "checked": 0, "started": 0, "errors": 0}

    checked = started = errors = 0
    now = datetime.now(timezone.utc).isoformat()

    for channel in channels:
        try:
            live = _fetch_live_stream(channel, extractor=extractor)
        except Exception as exc:
            errors += 1
            channel.last_error = str(exc)[:1000]
            logger.warning(
                "YouTube配信状態の取得に失敗しました（%s）: %s",
                channel.channel_id,
                exc,
                exc_info=True,
            )
            # Do not change the last known stream state on errors.
            continue

        checked += 1
        channel.last_checked_at = now
        channel.last_error = None
        state = db.session.get(YoutubeStreamState, channel.channel_id)
        first_observation = state is None
        if state is None:
            state = YoutubeStreamState(channel_id=channel.channel_id)
            db.session.add(state)

        if live:
            stream_id = live["stream_id"]
            state.is_live = True
            state.stream_id = stream_id
            state.title = live["title"]
            state.thumbnail_url = live["thumbnail_url"]
            state.stream_url = live["stream_url"]
            state.started_at = live["started_at"]

            baseline = channel.baseline_pending or first_observation
            if baseline or not channel.auto_open:
                state.last_processed_stream_id = stream_id
            elif state.last_processed_stream_id != stream_id:
                try:
                    opened = webbrowser.open(state.stream_url, new=2) if open_browser else True
                except Exception:
                    logger.exception("YouTube配信URLを開けませんでした: %s", state.stream_url)
                    opened = False
                if opened:
                    state.last_opened_stream_id = stream_id
                    state.last_processed_stream_id = stream_id
                    started += 1
        else:
            state.is_live = False
            state.stream_id = None
            state.title = None
            state.thumbnail_url = None
            state.stream_url = None
            state.started_at = None

        state.detected_at = now
        channel.baseline_pending = False

    config.baseline_pending = any(
        channel.baseline_pending
        for channel in YoutubeChannel.query.filter_by(is_monitoring=True).all()
    )
    db.session.commit()
    return {
        "enabled": True,
        "checked": checked,
        "started": started,
        "errors": errors,
        "baseline_pending": config.baseline_pending,
    }


def serialize_youtube_channel(channel):
    state = db.session.get(YoutubeStreamState, channel.channel_id)
    return {
        "channel_id": channel.channel_id,
        "channel_name": channel.channel_name,
        "channel_url": channel.channel_url,
        "is_monitoring": channel.is_monitoring,
        "auto_open": channel.auto_open,
        "baseline_pending": channel.baseline_pending,
        "last_checked_at": channel.last_checked_at,
        "last_error": channel.last_error,
        "state": state.to_dict() if state else None,
    }


def set_youtube_monitor_enabled(enabled):
    config = _get_monitor_config()
    enabled = bool(enabled)
    if enabled and not config.enabled:
        config.baseline_pending = True
        for channel in YoutubeChannel.query.all():
            if channel.is_monitoring:
                channel.baseline_pending = True
    config.enabled = enabled
    db.session.commit()
    return config
