"""MyProgress向けYouTube視聴実績API。"""

import re
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import quote

from flask import request

from app.models import Comment
from app.utils.api_response import success, error


_WATCH_DATE_PATTERN = re.compile(
    r"視聴日:\\s*(\\d{4}-\\d{2}-\\d{2})(?:\\s+(\\d+)\\s*回)?"
)
_DATE_FORMAT = "%Y-%m-%d"


def _parse_period():
    """start/endを検証し、両端を含む日付範囲を返す。"""
    start_value = request.args.get("start")
    end_value = request.args.get("end")
    if not start_value or not end_value:
        raise ValueError("start and end are required (YYYY-MM-DD)")

    try:
        start = datetime.strptime(start_value, _DATE_FORMAT).date()
        end = datetime.strptime(end_value, _DATE_FORMAT).date()
    except ValueError as exc:
        raise ValueError("Dates must use YYYY-MM-DD format") from exc

    if start > end:
        raise ValueError("start must be before or equal to end")
    return start, end


def _parse_watch_comment(content):
    """視聴日コメントから(date, count)を取得する。不正なコメントはNone。"""
    if not content:
        return None
    match = _WATCH_DATE_PATTERN.search(content)
    if not match:
        return None
    try:
        watched_on = datetime.strptime(match.group(1), _DATE_FORMAT).date()
    except ValueError:
        return None
    count = int(match.group(2)) if match.group(2) is not None else 1
    return watched_on, count


def _load_videos(cache_db, channel_ids):
    """指定チャンネルのキャッシュ動画を全件取得する。"""
    channel_ids = list(dict.fromkeys(channel_ids))
    if not channel_ids:
        return []
    total = cache_db.count_videos(channel_ids=channel_ids)
    if total <= 0:
        return []
    return cache_db.list_video_details(
        limit=total,
        offset=0,
        channel_ids=channel_ids,
        sort_by="published_at",
        sort_order="desc",
    )


def _load_watch_comments(video_ids):
    """SQLiteのIN句上限を避けて動画コメントを取得する。"""
    comments = []
    unique_ids = list(dict.fromkeys(video_ids))
    for offset in range(0, len(unique_ids), 500):
        chunk = unique_ids[offset:offset + 500]
        comments.extend(
            Comment.query.filter(
                Comment.video_id.in_(chunk),
                Comment.media_type == "youtube",
            ).order_by(Comment.created_at.asc(), Comment.id.asc()).all()
        )
    return comments


def _aggregate(videos, comments, start, end):
    """動画・コメントから期間内の視聴実績を集計する。"""
    video_by_id = {video["video_id"]: video for video in videos}
    video_stats = {
        video_id: {
            "view_count": 0,
            "estimated_watch_seconds": 0,
            "unknown_duration_view_count": 0,
            "daily": defaultdict(int),
        }
        for video_id in video_by_id
    }
    daily_counts = defaultdict(int)
    daily_seconds = defaultdict(int)

    for comment in comments:
        video_id = comment.video_id
        if video_id not in video_stats:
            continue
        parsed = _parse_watch_comment(comment.content)
        if parsed is None:
            continue
        watched_on, count = parsed
        if watched_on < start or watched_on > end or count <= 0:
            continue

        video = video_by_id[video_id]
        stats = video_stats[video_id]
        stats["view_count"] += count
        stats["daily"][watched_on.isoformat()] += count
        daily_counts[watched_on.isoformat()] += count

        duration = video.get("duration")
        if isinstance(duration, (int, float)) and duration >= 0:
            seconds = int(duration) * count
            stats["estimated_watch_seconds"] += seconds
            daily_seconds[watched_on.isoformat()] += seconds
        else:
            stats["unknown_duration_view_count"] += count

    total_views = sum(item["view_count"] for item in video_stats.values())
    total_seconds = sum(
        item["estimated_watch_seconds"] for item in video_stats.values()
    )
    watched_video_count = sum(
        1 for item in video_stats.values() if item["view_count"] > 0
    )
    return {
        "summary": {
            "view_count": total_views,
            "estimated_watch_seconds": total_seconds,
            "watched_video_count": watched_video_count,
            "watched_days": len(daily_counts),
            "unknown_duration_view_count": sum(
                item["unknown_duration_view_count"] for item in video_stats.values()
            ),
        },
        "daily": [
            {
                "date": day,
                "view_count": daily_counts[day],
                "estimated_watch_seconds": daily_seconds[day],
            }
            for day in sorted(daily_counts)
        ],
        "video_stats": video_stats,
    }


def _thumbnail_url(video):
    """キャッシュURLを優先し、既存のTHUMBNAIL_DIRフォールバックも利用する。"""
    for key in ("thumbnail_high", "thumbnail_medium", "thumbnail_default"):
        value = video.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    from app.views.media_api import _get_local_thumbnail_filename

    filename = _get_local_thumbnail_filename(video.get("video_id"))
    return f"/api/media/thumbnails/{quote(filename)}" if filename else None


def _format_video(video, stats):
    return {
        "video_id": video["video_id"],
        "title": video.get("title") or video["video_id"],
        "channel_id": video.get("channel_id"),
        "channel_title": video.get("channel_title"),
        "published_at": video.get("published_at"),
        "duration_seconds": video.get("duration"),
        "thumbnail_url": _thumbnail_url(video),
        "view_count": stats["view_count"],
        "estimated_watch_seconds": stats["estimated_watch_seconds"],
        "unknown_duration_view_count": stats["unknown_duration_view_count"],
        "daily": [
            {"date": day, "view_count": count}
            for day, count in sorted(stats["daily"].items())
        ],
    }


def register_my_progress_routes(api_bp):
    """MyProgressのYouTube集計ルートを登録する。"""

    @api_bp.route("/api/my-progress/youtube", methods=["GET"])
    def get_my_progress_youtube():
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            start, end = _parse_period()
            cache_db = YouTubeDB()
            channels = cache_db.list_all_channels()
            channel_ids = [channel["channel_id"] for channel in channels]
            videos = _load_videos(cache_db, channel_ids)
            comments = _load_watch_comments(
                video["video_id"] for video in videos
            )
            overall = _aggregate(videos, comments, start, end)

            channel_by_id = {
                channel["channel_id"]: channel for channel in channels
            }
            tag_channels = defaultdict(set)
            for channel in channels:
                for tag in channel.get("tags") or []:
                    if isinstance(tag, str) and tag.strip():
                        tag_channels[tag.strip()].add(channel["channel_id"])

            video_by_channel = defaultdict(list)
            for video in videos:
                video_by_channel[video["channel_id"]].append(video)

            tags = []
            for tag, tagged_channel_ids in sorted(
                tag_channels.items(), key=lambda item: item[0].casefold()
            ):
                tag_videos = [
                    video
                    for channel_id in tagged_channel_ids
                    for video in video_by_channel.get(channel_id, [])
                ]
                tag_video_ids = {video["video_id"] for video in tag_videos}
                tag_comments = [
                    comment for comment in comments
                    if comment.video_id in tag_video_ids
                ]
                result = _aggregate(tag_videos, tag_comments, start, end)
                tags.append({
                    "tag": tag,
                    "channel_count": len(tagged_channel_ids),
                    "video_count": len(tag_videos),
                    **result["summary"],
                })

            return success({
                "period": {"start": start.isoformat(), "end": end.isoformat()},
                "summary": overall["summary"],
                "daily": overall["daily"],
                "tags": tags,
            })
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return error(str(exc), 500)

    @api_bp.route("/api/my-progress/youtube/tags/<path:tag>", methods=["GET"])
    def get_my_progress_youtube_tag(tag):
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            start, end = _parse_period()
            tag = tag.strip()
            if not tag:
                return error("tag is required", 400)

            cache_db = YouTubeDB()
            channel_ids = cache_db.list_channel_ids_by_tag(tag)
            videos = _load_videos(cache_db, channel_ids)
            comments = _load_watch_comments(
                video["video_id"] for video in videos
            )
            result = _aggregate(videos, comments, start, end)
            watched_videos = [
                _format_video(video, result["video_stats"][video["video_id"]])
                for video in videos
                if result["video_stats"][video["video_id"]]["view_count"] > 0
            ]
            watched_videos.sort(
                key=lambda item: (-item["view_count"], item["title"].casefold())
            )
            return success({
                "tag": tag,
                "period": {"start": start.isoformat(), "end": end.isoformat()},
                "channel_count": len(channel_ids),
                "video_count": len(videos),
                "summary": result["summary"],
                "daily": result["daily"],
                "videos": watched_videos,
            })
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return error(str(exc), 500)

    @api_bp.route("/api/my-progress/youtube/videos/<video_id>", methods=["GET"])
    def get_my_progress_youtube_video(video_id):
        from myutils.youtube_api.youtube_db import YouTubeDB

        try:
            start, end = _parse_period()
            cache_db = YouTubeDB()
            video = cache_db.get_video_details_by_id(video_id)
            if video is None:
                return error("Video not found", 404)

            comments = _load_watch_comments([video_id])
            result = _aggregate([video], comments, start, end)
            stats = result["video_stats"][video_id]
            return success({
                "period": {"start": start.isoformat(), "end": end.isoformat()},
                "video": _format_video(video, stats),
                "summary": result["summary"],
                "daily": result["daily"],
            })
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return error(str(exc), 500)
