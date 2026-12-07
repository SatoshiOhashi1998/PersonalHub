import threading
import traceback

import requests
from flask import request

from app.utils.api_response import success, error
from app.youtube.youtube_api import create_youtube_api
from myutils.youtube_api.youtube_comment_cache import YouTubeCommentCache


def _fetch_comment_page(video_id, order, page_token):
    api = create_youtube_api()
    response = api.client.call(
        "commentThreads",
        "list",
        part="snippet,replies",
        videoId=video_id,
        order=order,
        maxResults=100,
        pageToken=page_token or None,
        textFormat="plainText",
    )
    cache = YouTubeCommentCache(api.db.db_path)
    cache.save_page(video_id, order, page_token, response)
    return cache.get_page(video_id, order, page_token)


def register_youtube_comment_routes(api_bp):
    """YouTube公開コメントの取得・キャッシュAPIを登録する。"""

    @api_bp.route("/api/youtube/videos/<video_id>/comments", methods=["GET"])
    def list_youtube_comments(video_id):
        order = request.args.get("order", "relevance").lower()
        if order not in ("relevance", "time"):
            return error("order must be relevance or time", 400)

        page_token = request.args.get("page_token") or None
        force_refresh = request.args.get("force_refresh", "false").lower() in (
            "1", "true", "yes",
        )

        try:
            api = create_youtube_api()
            cache = YouTubeCommentCache(api.db.db_path)
            cached = None if force_refresh else cache.get_page(
                video_id, order, page_token
            )

            if cached and not cached["cache"]["stale"]:
                return success(cached)

            if cached and cached["cache"]["stale"]:
                # Stale-while-revalidate: return the last known page immediately.
                # The refresh is independent of the response and uses the same
                # page token/order key so it replaces only this cached page.
                worker = threading.Thread(
                    target=_safe_refresh,
                    args=(video_id, order, page_token),
                    daemon=True,
                )
                worker.start()
                cached["cache"]["refreshing"] = True
                return success(cached)

            return success(_fetch_comment_page(video_id, order, page_token))
        except Exception as exc:
            traceback.print_exc()
            return error(str(exc), 502)

    @api_bp.route("/api/youtube/comments/<comment_id>/replies", methods=["GET"])
    def list_youtube_comment_replies(comment_id):
        try:
            api = create_youtube_api()
            cache = YouTubeCommentCache(api.db.db_path)
            # Resolve the owning thread from the shared cache.
            import sqlite3
            with sqlite3.connect(api.db.db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    """SELECT thread_id, total_reply_count
                       FROM youtube_comment_threads
                       WHERE top_level_comment_id=?""",
                    (comment_id,),
                ).fetchone()

            if not row:
                return error("Comment thread not found in cache", 404)

            replies = cache.get_replies(row["thread_id"])
            if len(replies) < row["total_reply_count"]:
                from app.youtube.playlist_oauth import get_access_token

                try:
                    access_token = get_access_token()
                except Exception:
                    if not replies:
                        return error("全返信の取得にはYouTube OAuth連携が必要です。", 403)
                    return success({
                        "items": replies,
                        "pagination": {"next_page_token": None, "has_next_page": False},
                        "limited": True,
                    })

                response = requests.get(
                    "https://www.googleapis.com/youtube/v3/comments",
                    params={
                        "part": "snippet",
                        "parentId": comment_id,
                        "maxResults": 100,
                        "textFormat": "plainText",
                    },
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=20,
                )
                if not response.ok:
                    if not replies:
                        return error("全返信の取得にはYouTube OAuth連携が必要です。", 403)
                    return success({
                        "items": replies,
                        "pagination": {"next_page_token": None, "has_next_page": False},
                        "limited": True,
                    })
                response = response.json()
                fetched = response.get("items", [])
                now = __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc
                ).isoformat().replace("+00:00", "Z")
                with sqlite3.connect(api.db.db_path) as conn:
                    for item in fetched:
                        snippet = item.get("snippet", {})
                        author = snippet.get("authorChannelId", {})
                        conn.execute(
                            """INSERT INTO youtube_comments (
                                comment_id, thread_id, parent_id, author_name,
                                author_channel_id, author_profile_image_url,
                                text_display, text_original, published_at, updated_at,
                                like_count, fetched_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(comment_id) DO UPDATE SET
                                author_name=excluded.author_name,
                                author_channel_id=excluded.author_channel_id,
                                author_profile_image_url=excluded.author_profile_image_url,
                                text_display=excluded.text_display,
                                text_original=excluded.text_original,
                                published_at=excluded.published_at,
                                updated_at=excluded.updated_at,
                                like_count=excluded.like_count,
                                fetched_at=excluded.fetched_at""",
                            (
                                item.get("id"), row["thread_id"], snippet.get("parentId"),
                                snippet.get("authorDisplayName"), author.get("value"),
                                snippet.get("authorProfileImageUrl"),
                                snippet.get("textDisplay"), snippet.get("textOriginal"),
                                snippet.get("publishedAt"), snippet.get("updatedAt"),
                                int(snippet.get("likeCount") or 0), now,
                            ),
                        )
                replies = cache.get_replies(row["thread_id"])

            return success({
                "items": replies,
                "pagination": {
                    "next_page_token": response.get("nextPageToken") if 'response' in locals() else None,
                    "has_next_page": bool(response.get("nextPageToken")) if 'response' in locals() else False,
                },
            })
        except Exception as exc:
            traceback.print_exc()
            return error(str(exc), 502)


def _safe_refresh(video_id, order, page_token):
    try:
        _fetch_comment_page(video_id, order, page_token)
    except Exception:
        traceback.print_exc()
