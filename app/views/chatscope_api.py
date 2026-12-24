"""ChatScope向けのYouTube Live Chat検索API。"""

import os
import sqlite3
import traceback
from datetime import date, timedelta

from flask import request

from app.utils.api_response import success, error


def _comments_db_path():
    path = os.getenv("COMMENTS_DB_PATH")
    if not path:
        raise RuntimeError(
            "COMMENTS_DB_PATH is not configured. Set it to the collector's comments.db path."
        )
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Live Chat database not found: {path}")
    return path


def _parse_search_filters():
    keyword = request.args.get("q", "").strip()
    keyword_mode = request.args.get("keyword_mode", "and").lower()
    if keyword_mode not in ("and", "or"):
        raise ValueError("keyword_mode must be and or or")

    keywords = [part.strip() for part in keyword.split() if part.strip()]
    channels = [value.strip() for value in request.args.getlist("channel") if value.strip()]
    excluded_channels = [
        value.strip() for value in request.args.getlist("exclude_channel") if value.strip()
    ]
    title = request.args.get("title", "").strip()
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    period = request.args.get("period", "3months")
    min_count = request.args.get("min_count", "1")
    try:
        min_count = max(int(min_count), 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("min_count must be a non-negative integer") from exc

    if period and not start_date and not end_date:
        today = date.today()
        if period == "1month":
            start_date = (today - timedelta(days=30)).isoformat()
        elif period == "3months":
            start_date = (today - timedelta(days=90)).isoformat()
        elif period == "1year":
            start_date = (today - timedelta(days=365)).isoformat()
        elif period != "all":
            raise ValueError("period must be 1month, 3months, 1year, or all")

    for value in (start_date, end_date):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("Dates must use YYYY-MM-DD format") from exc
    if start_date and end_date and start_date > end_date:
        raise ValueError("start_date must be before or equal to end_date")

    return {
        "keywords": keywords,
        "keyword_mode": keyword_mode,
        "channels": channels,
        "excluded_channels": excluded_channels,
        "title": title,
        "start_date": start_date,
        "end_date": end_date,
        "min_count": min_count,
    }


def _where_clause(filters, video_id=None):
    conditions = []
    params = []
    if video_id:
        conditions.append("video_id = ?")
        params.append(video_id)

    if filters["keywords"]:
        keyword_conditions = ["LOWER(comment) LIKE LOWER(?)" for _ in filters["keywords"]]
        joiner = " AND " if filters["keyword_mode"] == "and" else " OR "
        conditions.append("(" + joiner.join(keyword_conditions) + ")")
        params.extend(f"%{word}%" for word in filters["keywords"])

    if filters["channels"]:
        channel_conditions = ["LOWER(channel) LIKE LOWER(?)" for _ in filters["channels"]]
        conditions.append("(" + " OR ".join(channel_conditions) + ")")
        params.extend(f"%{value}%" for value in filters["channels"])
    if filters["excluded_channels"]:
        excluded_conditions = [
            "LOWER(channel) NOT LIKE LOWER(?)" for _ in filters["excluded_channels"]
        ]
        conditions.extend(excluded_conditions)
        params.extend(f"%{value}%" for value in filters["excluded_channels"])
    if filters["title"]:
        conditions.append("LOWER(title) LIKE LOWER(?)")
        params.append(f"%{filters['title']}%")
    if filters["start_date"]:
        conditions.append("date >= ?")
        params.append(filters["start_date"])
    if filters["end_date"]:
        conditions.append("date <= ?")
        params.append(filters["end_date"])

    return (" WHERE " + " AND ".join(conditions) if conditions else ""), params


def register_chatscope_routes(api_bp):
    """ChatScopeの検索・動画別コメントAPIを登録する。"""


    @api_bp.route("/api/chatscope/channels", methods=["GET"])
    def list_chatscope_channels():
        """コメントDBに登録されているチャンネル名一覧を返す。"""
        try:
            with sqlite3.connect(_comments_db_path()) as conn:
                rows = conn.execute(
                    "SELECT DISTINCT channel FROM comments "
                    "WHERE channel IS NOT NULL AND TRIM(channel) != '' "
                    "ORDER BY channel COLLATE NOCASE"
                ).fetchall()
            return success({"items": [row[0] for row in rows]})
        except Exception as exc:
            traceback.print_exc()
            return error(
                str(exc),
                503 if "COMMENTS_DB_PATH" in str(exc) or "database not found" in str(exc) else 500,
            )

    @api_bp.route("/api/chatscope/search", methods=["GET"])
    def search_chatscope_videos():
        try:
            filters = _parse_search_filters()
            where, params = _where_clause(filters)
            page = max(request.args.get("page", 1, type=int), 1)
            per_page = min(max(request.args.get("per_page", 20, type=int), 1), 100)
            sort = request.args.get("sort", "date_desc")
            order_by = {
                "date_desc": "latest_date DESC, video_id ASC",
                "date_asc": "latest_date ASC, video_id ASC",
                "count_desc": "matched_count DESC, latest_date DESC",
            }.get(sort)
            if not order_by:
                return error("sort must be date_desc, date_asc, or count_desc", 400)

            with sqlite3.connect(_comments_db_path()) as conn:
                conn.row_factory = sqlite3.Row
                having = " HAVING COUNT(*) >= ?"
                grouped_params = [*params, filters["min_count"]]
                total = conn.execute(
                    f"SELECT COUNT(*) FROM (SELECT video_id FROM comments{where} GROUP BY video_id{having})",
                    grouped_params,
                ).fetchone()[0]
                rows = conn.execute(
                    f"""
                    SELECT video_id, title, channel, url, date,
                           COUNT(*) AS matched_count,
                           MAX(date) AS latest_date
                    FROM comments{where}
                    GROUP BY video_id{having}
                    ORDER BY {order_by}
                    LIMIT ? OFFSET ?
                    """,
                    [*grouped_params, per_page, (page - 1) * per_page],
                ).fetchall()

            items = [{
                "video_id": row["video_id"],
                "title": row["title"],
                "channel": row["channel"],
                "url": row["url"],
                "date": row["latest_date"] or row["date"],
                "thumbnail_url": f"https://i.ytimg.com/vi/{row['video_id']}/hqdefault.jpg",
                "matched_count": row["matched_count"],
            } for row in rows]
            return success({
                "items": items,
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "total_pages": (total + per_page - 1) // per_page,
                },
            })
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            traceback.print_exc()
            return error(str(exc), 503 if "COMMENTS_DB_PATH" in str(exc) or "database not found" in str(exc) else 500)

    @api_bp.route("/api/chatscope/videos/<video_id>/comments", methods=["GET"])
    def list_chatscope_video_comments(video_id):
        try:
            filters = _parse_search_filters()
            where, params = _where_clause(filters, video_id=video_id)
            page = max(request.args.get("page", 1, type=int), 1)
            per_page = min(max(request.args.get("per_page", 100, type=int), 1), 500)

            with sqlite3.connect(_comments_db_path()) as conn:
                conn.row_factory = sqlite3.Row
                total = conn.execute(
                    f"SELECT COUNT(*) FROM comments{where}", params
                ).fetchone()[0]
                rows = conn.execute(
                    f"""
                    WITH parsed_comments AS (
                        SELECT
                            id, timestamp, comment, author_name, title, channel, date,
                            CASE
                                WHEN timestamp IS NULL OR TRIM(timestamp) = '' THEN NULL
                                WHEN instr(
                                    substr(timestamp, instr(timestamp, ':') + 1), ':'
                                ) > 0 THEN
                                    CAST(
                                        substr(timestamp, 1, instr(timestamp, ':') - 1)
                                        AS INTEGER
                                    ) * 3600
                                    + CAST(
                                        substr(
                                            timestamp,
                                            instr(timestamp, ':') + 1,
                                            instr(
                                                substr(timestamp, instr(timestamp, ':') + 1),
                                                ':'
                                            ) - 1
                                        ) AS INTEGER
                                    ) * 60
                                    + CAST(
                                        substr(
                                            timestamp,
                                            instr(timestamp, ':')
                                            + instr(
                                                substr(timestamp, instr(timestamp, ':') + 1),
                                                ':'
                                            ) + 1
                                        ) AS INTEGER
                                    )
                                ELSE
                                    CAST(
                                        substr(timestamp, 1, instr(timestamp, ':') - 1)
                                        AS INTEGER
                                    ) * 60
                                    + CAST(
                                        substr(timestamp, instr(timestamp, ':') + 1)
                                        AS INTEGER
                                    )
                            END AS timestamp_seconds
                        FROM comments{where}
                    )
                    SELECT id, timestamp, comment, author_name, title, channel, date
                    FROM parsed_comments
                    ORDER BY
                        timestamp_seconds IS NULL ASC,
                        timestamp_seconds ASC,
                        id ASC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, per_page, (page - 1) * per_page],
                ).fetchall()
                video = conn.execute(
                    "SELECT video_id, title, channel, url, MAX(date) AS date "
                    "FROM comments WHERE video_id = ? GROUP BY video_id",
                    (video_id,),
                ).fetchone()

            if video is None:
                return error("Video not found", 404)

            return success({
                "video": {
                    "video_id": video["video_id"],
                    "title": video["title"],
                    "channel": video["channel"],
                    "url": video["url"],
                    "date": video["date"],
                    "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                },
                "items": [{
                    "id": row["id"],
                    "timestamp": row["timestamp"],
                    "comment": row["comment"],
                    "author_name": row["author_name"],
                    "date": row["date"],
                } for row in rows],
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "total_pages": (total + per_page - 1) // per_page,
                },
            })
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            traceback.print_exc()
            return error(str(exc), 503 if "COMMENTS_DB_PATH" in str(exc) or "database not found" in str(exc) else 500)
