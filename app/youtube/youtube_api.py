import json
import sqlite3
import time

from myutils.youtube_api import create_youtube_api
from myutils.youtube_api.converters import parse_duration, video_from_api_item


CHANNEL_VIDEO_CACHE_TTL = 900


def fetch_youtube_channel_info(channel_id: str) -> dict:
    """Return cached YouTube channel metadata, fetching it when not cached."""
    if not channel_id:
        return None

    yt_api = create_youtube_api()
    channel = yt_api.get_channel_details_with_cache(channel_id)
    if not channel:
        return None

    thumbnail = (
        channel.get("thumbnail_high")
        or channel.get("thumbnail_medium")
        or channel.get("thumbnail_default")
    )
    return {
        "youtube_channel_title": channel.get("channel_title", ""),
        "youtube_thumbnail": thumbnail,
    }


def fetch_youtube_videos(query: str, max_results: int = 45) -> list:
    """YouTube Data APIを使用して動画を検索し、整形したリストを返す"""
    if not query:
        return []

    yt_api = create_youtube_api()
    response = yt_api.search_videos(query=query, max_results=max_results)
    items = []

    for item in response.get("items", []):
        if "videoId" not in item.get("id", {}):
            continue

        video_id = item["id"]["videoId"]
        snippet = item["snippet"]

        items.append({
            "id": video_id,
            "filetitle": snippet["title"],
            "dirpath": f"YouTube / {snippet['channelTitle']}",
            "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url"),
            "type": "youtube",
        })

    return items


def fetch_youtube_live_status(video_id: str):
    """YouTube Data APIの配信メタデータから動画のLIVE状態を判定する。

    True: 配信中 / False: 通常動画・配信終了・配信予定 / None: 判定不能
    """
    if not video_id:
        return None

    yt_api = create_youtube_api()
    response = yt_api.client.call(
        "videos",
        "list",
        part="snippet,liveStreamingDetails",
        id=video_id,
    )
    items = response.get("items", [])
    if not items:
        return None

    item = items[0]
    snippet = item.get("snippet", {})
    live_details = item.get("liveStreamingDetails", {})
    is_live = (
        snippet.get("liveBroadcastContent") == "live"
        or (
            bool(live_details.get("actualStartTime"))
            and not live_details.get("actualEndTime")
        )
    )
    return bool(is_live)


def fetch_youtube_video_info(video_id: str) -> dict:
    """YouTubeの動画詳細をキャッシュ優先で取得し、PersonalHub用に整形する。"""
    yt_api = create_youtube_api()
    video = yt_api.get_video_details_with_cache(video_id)

    if video is None:
        return None

    channel_title = video.get("channel_title")

    return {
        "id": video["video_id"],
        "filetitle": video["title"],
        "dirpath": f"YouTube / {channel_title}" if channel_title else "YouTube",
        "thumbnail": video.get("thumbnail_high"),
        "type": "youtube",
    }


def _read_channel_video_cache(db_path: str, channel_id: str):
    """myutilsのYouTube DB内に保存したチャンネル一覧キャッシュを読む。"""
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS channel_video_snapshots (
                channel_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                fetched_at REAL NOT NULL
            )
            """
        )
        row = connection.execute(
            """
            SELECT payload, fetched_at
            FROM channel_video_snapshots
            WHERE channel_id = ?
            """,
            (channel_id,),
        ).fetchone()

    if not row or time.time() - row[1] >= CHANNEL_VIDEO_CACHE_TTL:
        return None

    try:
        return json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None


def _write_channel_video_cache(db_path: str, channel_id: str, videos: list):
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS channel_video_snapshots (
                channel_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                fetched_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO channel_video_snapshots (channel_id, payload, fetched_at)
            VALUES (?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                payload = excluded.payload,
                fetched_at = excluded.fetched_at
            """,
            (channel_id, json.dumps(videos, ensure_ascii=False), time.time()),
        )


def fetch_channel_youtube_videos(
    channel_id: str,
    max_results: int = 50,
    force_refresh: bool = False,
) -> list:
    """チャンネルの最新動画を取得し、ライブ状態を分類して返す。

    myutilsのYouTube SQLite DBに15分間のスナップショットキャッシュを置く。
    キャッシュ期限内はYouTube APIを呼ばず、期限切れ時のみuploadsプレイリストと
    videos.listを使って更新する。Search APIは使用しない。
    """
    if not channel_id or not channel_id.startswith("UC"):
        raise ValueError("youtube_idにはUCから始まるチャンネルIDを指定してください。")

    yt_api = create_youtube_api()
    if not force_refresh:
        cached = _read_channel_video_cache(yt_api.db.db_path, channel_id)
        if cached is not None:
            return cached[:max_results]

    playlist_id = f"UU{channel_id[2:]}"
    page = yt_api.get_playlist_items(
        playlist_id=playlist_id,
        max_results=min(max(int(max_results), 1), 50),
    )

    video_ids = [
        item.get("snippet", {}).get("resourceId", {}).get("videoId")
        for item in page.get("items", [])
    ]
    video_ids = [video_id for video_id in video_ids if video_id]

    if not video_ids:
        _write_channel_video_cache(yt_api.db.db_path, channel_id, [])
        return []

    response = yt_api.client.call(
        "videos",
        "list",
        part="snippet,contentDetails,liveStreamingDetails",
        id=",".join(video_ids),
    )

    videos_by_id = {
        item.get("id"): item
        for item in response.get("items", [])
        if item.get("id")
    }

    videos = []
    for video_id in video_ids:
        item = videos_by_id.get(video_id)
        if not item:
            continue

        snippet = item.get("snippet", {})
        details = item.get("liveStreamingDetails", {})
        content_details = item.get("contentDetails", {})
        duration = parse_duration(content_details.get("duration", ""))

        actual_start = details.get("actualStartTime")
        actual_end = details.get("actualEndTime")
        scheduled_start = details.get("scheduledStartTime")
        broadcast_state = snippet.get("liveBroadcastContent")

        if (actual_start and not actual_end) or broadcast_state == "live":
            status = "live"
        elif (scheduled_start and not actual_start) or broadcast_state == "upcoming":
            status = "upcoming"
        else:
            status = "archive"

        channel_title = snippet.get("channelTitle", "")
        if channel_title:
            yt_api.db.insert_channel(channel_id, channel_title)
        yt_api.db.upsert_video(video_from_api_item(item))

        thumbnails = snippet.get("thumbnails", {})
        thumbnail = (
            thumbnails.get("maxres")
            or thumbnails.get("high")
            or thumbnails.get("medium")
            or thumbnails.get("default")
            or {}
        ).get("url")

        videos.append({
            "id": video_id,
            "title": snippet.get("title", ""),
            "description": snippet.get("description", ""),
            "channel_id": snippet.get("channelId", channel_id),
            "channel_title": channel_title,
            "published_at": snippet.get("publishedAt"),
            "thumbnail": thumbnail,
            "duration_seconds": duration,
            "status": status,
            "scheduled_start_time": scheduled_start,
            "actual_start_time": actual_start,
            "actual_end_time": actual_end,
            "url": f"https://www.youtube.com/watch?v={video_id}",
        })

    _write_channel_video_cache(yt_api.db.db_path, channel_id, videos)
    return videos
