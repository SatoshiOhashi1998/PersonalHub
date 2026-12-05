import re


def parse_keyword_groups(query):
    """空白をAND、独立したORをグループ区切りとして解析する。引用符内は一語として扱う。"""
    if not query or not query.strip():
        return []

    tokens = re.findall(r'"([^"]+)"|\'([^\']+)\'|(\S+)', query)
    groups = [[]]
    for double_quoted, single_quoted, plain in tokens:
        token = double_quoted or single_quoted or plain
        if not double_quoted and not single_quoted and token.upper() == "OR":
            if not groups[-1]:
                raise ValueError("ORの前後には検索キーワードが必要です。")
            groups.append([])
        elif token:
            groups[-1].append(token)

    if not groups[-1]:
        raise ValueError("ORの前後には検索キーワードが必要です。")
    return groups


def search_cached_videos(cache_db, *, query="", search_field="all", tags=None,
                         tag_operator="or", page=1, per_page=45,
                         sort_by="published_at", sort_order="desc"):
    groups = parse_keyword_groups(query)
    tags = list(dict.fromkeys(t.strip() for t in (tags or []) if t.strip()))
    if tag_operator not in {"and", "or"}:
        raise ValueError("tag_operatorはandまたはorを指定してください。")

    fields = {
        "all": ("videos.video_id", "videos.title", "videos.channel_id", "channels.channel_title"),
        "video_id": ("videos.video_id",),
        "title": ("videos.title",),
        "channel_title": ("channels.channel_title",),
        "channel_id": ("videos.channel_id",),
    }
    if search_field not in fields:
        raise ValueError("search_fieldの指定が不正です。")

    clauses, params = [], []
    group_sql = []
    for group in groups:
        terms = []
        for term in group:
            terms.append("(" + " OR ".join(f"{field} LIKE ?" for field in fields[search_field]) + ")")
            params.extend([f"%{term}%"] * len(fields[search_field]))
        group_sql.append("(" + " AND ".join(terms) + ")")
    if group_sql:
        clauses.append("(" + " OR ".join(group_sql) + ")")

    if tags:
        channel_sets = [set(cache_db.list_channel_ids_by_tag(tag)) for tag in tags]
        ids = set.intersection(*channel_sets) if tag_operator == "and" else set.union(*channel_sets)
        ids = sorted(ids)
        if ids:
            clauses.append("videos.channel_id IN (" + ",".join("?" for _ in ids) + ")")
            params.extend(ids)
        else:
            clauses.append("1 = 0")

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sort_columns = {
        "published_at": "videos.published_at",
        "title": "videos.title COLLATE NOCASE",
        "channel_title": "channels.channel_title COLLATE NOCASE",
    }
    if sort_by not in sort_columns:
        raise ValueError("sort_byの指定が不正です。")
    direction = "ASC" if sort_order == "asc" else "DESC"
    base = " FROM videos LEFT JOIN channels ON channels.channel_id = videos.channel_id"
    with cache_db._connect() as conn:
        total = conn.execute("SELECT COUNT(*)" + base + where_sql, params).fetchone()[0]
        rows = conn.execute(
            "SELECT videos.video_id, videos.title, videos.channel_id, channels.channel_title, "
            "videos.published_at, videos.duration, videos.thumbnail_default, "
            "videos.thumbnail_medium, videos.thumbnail_high" + base + where_sql +
            f" ORDER BY {sort_columns[sort_by]} {direction}, videos.video_id ASC LIMIT ? OFFSET ?",
            [*params, per_page, (page - 1) * per_page],
        ).fetchall()

    keys = ("video_id", "title", "channel_id", "channel_title", "published_at",
            "duration", "thumbnail_default", "thumbnail_medium", "thumbnail_high")
    return {
        "items": [dict(zip(keys, row)) for row in rows],
        "pagination": {"page": page, "per_page": per_page, "total": total,
                       "total_pages": (total + per_page - 1) // per_page},
    }
