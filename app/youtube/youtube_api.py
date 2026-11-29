from myutils.youtube_api import create_youtube_api
from myutils.youtube_api.converters import parse_duration, video_from_api_item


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


def fetch_youtube_video_info(video_id: str) -> dict:
    """YouTube Data APIを使用して指定動画の詳細情報を取得する"""
    yt_api = create_youtube_api()
    item = yt_api.get_video_details_with_cache(video_id)

    if item is None:
        return None

    snippet = item["snippet"]

    return {
        "id": video_id,
        "filetitle": snippet["title"],
        "dirpath": f"YouTube / {snippet['channelTitle']}",
        "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url"),
        "type": "youtube",
    }


def fetch_channel_youtube_videos(channel_id: str, max_results: int = 50) -> list:
    """チャンネルのアップロード一覧を取得し、配信状態を分類して返す。

    Search API（search.list）は使用せず、uploadsプレイリストとvideos.listを
    使用する。これにより検索APIより少ないクォータで最新動画の状態を取得できる。
    取得した動画情報はmyutilsのYouTube SQLiteキャッシュにも保存する。
    """
    if not channel_id or not channel_id.startswith("UC"):
        raise ValueError("youtube_idにはUCから始まるチャンネルIDを指定してください。")

    yt_api = create_youtube_api()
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

        # 既存のYouTubeキャッシュDBにも反映する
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

    return videos
