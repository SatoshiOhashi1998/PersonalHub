import re


def parse_keyword_groups(query):
    """Parse whitespace-AND groups separated by an explicit OR operator."""
    if not query or not query.strip():
        return []

    tokens = re.findall(r'"([^"]+)"|\'([^\']+)\'|(\S+)', query)
    groups = [[]]
    for quoted_double, quoted_single, plain in tokens:
        token = quoted_double or quoted_single or plain
        if token.upper() == "OR":
            if not groups[-1]:
                raise ValueError("ORの前後には検索キーワードが必要です。")
            groups.append([])
            continue
        if token:
            groups[-1].append(token)

    if not groups[-1]:
        raise ValueError("ORの前後には検索キーワードが必要です。")
    return groups


def search_cached_videos(
    cache_db,
    *,
    keyword_groups=None,
    search_field="all",
    tags=None,
    tag_operator="or",
    page=1,
    per_page=30,
    sort_by="published_at",
    sort_order="desc",
    channel_id=None,
    start_date=None,
    end_date=None,
):
    """Search cached videos with grouped keywords and multi-tag filtering."""
    keyword_groups = keyword_groups or []
    tags = list(dict.fromkeys(tag.strip() for tag in (tags or []) if tag.strip()))

    if tag_operator not in {"and", "or"}:
        raise ValueError("tag_operatorはandまたはorを指定してください。")

    fields = {
        "all": (
            "videos.video_id", "videos.title", "videos.channel_id",
            "channels.channel_title",
        ),
        "video_id": ("videos.video_id",),
        "title": ("videos.title",),
        "channel_title": ("channels.channel_title",),
        "channel_id": ("videos.channel_id",),
    }
    if search_field not in fields:
        raise ValueError("search_fieldの指定が不正です。")

    where = []
    params = []

    if keyword_groups:
        group_clauses = []
        for group in keyword_groups:
            if not group:
                continue
            term_clauses = []
            for term in group:
                searchable = fields[search_field]
                term_clauses.append(
                    "(" + " OR ".join(f"{field} LIKE ?" for field in searchable) + ")"
                )
                params.extend([f"%{term}%"] * len(searchable))
            group_clauses.append("(" + " AND ".join(term_clauses) + ")")
        if group_clauses:
            where.append("(" + " OR ".join(group_clauses) + ")")

    if channel_id:
        where.append("videos.channel_id = ?")
        params.append(channel_id)

    if tags:
        channel_sets = [set(cache_db.list_channel_ids_by_tag(tag)) for tag in tags]
        if tag_operator == "and":
            channel_ids = set.intersection(*channel_sets) if channel_sets else set()
        else:
            channel_ids = set.union(*channel_sets) if channel_sets else set()
        ordered_channel_ids = sorted(channel_ids)
        if not ordered_channel_ids:
            where.append("1 = 0")
        else:
            where.append(
                "videos.channel_id IN (" + ", ".join("?" for _ in ordered_channel_ids) + ")"
            )
            params.extend(ordered_channel_ids)

    if start_date:
        where.append("date(videos.published_at) >= date(?)")
        params.append(start_date)
    if end_date:
        where.append("date(videos.published_at) <= date(?)")
        params.append(end_date)

    where_sql = " WHERE " + " AND ".join(where) if where else ""
    sort_columns = {
        "published_at": "videos.published_at",
        "title": "videos.title COLLATE NOCASE",
        "channel_title": "channels.channel_title COLLATE NOCASE",
    }
    order_column = sort_columns.get(sort_by)
    if order_column is None:
        raise ValueError("sort_byの指定が不正です。")
    order_direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"

    base_sql = """
        FROM videos
        LEFT JOIN channels ON channels.channel_id = videos.channel_id
    """
    with cache_db._connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) " + base_sql + where_sql,
            params,
        ).fetchone()[0]
        rows = conn.execute(
            """
            SELECT
                videos.video_id, videos.title, videos.channel_id,
                channels.channel_title, videos.published_at, videos.duration,
                videos.thumbnail_default, videos.thumbnail_medium,
                videos.thumbnail_high
            """ + base_sql + where_sql + f"""
            ORDER BY {order_column} {order_direction}, videos.video_id ASC
            LIMIT ? OFFSET ?
            """,
            [*params, per_page, (page - 1) * per_page],
        ).fetchall()

    keys = (
        "video_id", "title", "channel_id", "channel_title", "published_at",
        "duration", "thumbnail_default", "thumbnail_medium", "thumbnail_high",
    )
    return {
        "items": [dict(zip(keys, row)) for row in rows],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": (total + per_page - 1) // per_page,
        },
        "summary": {
            "videos": cache_db.count_videos(),
            "channels": cache_db.count_channels(),
        },
    }
