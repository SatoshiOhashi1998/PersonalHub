"""Obsidian Web Clipper Markdown parser and image importer."""
import os
import re
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import frontmatter

IMAGE_RE = re.compile(r"!\[[^\]]*\]\((https?://[^\s)]+)\)", re.IGNORECASE)
ALLOWED_IMAGE_HOSTS = {"pbs.twimg.com"}
MAX_MARKDOWN_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 100 * 1024 * 1024


def parse_markdown(path):
    if path.stat().st_size > MAX_MARKDOWN_BYTES:
        raise ValueError("Markdownファイルが大きすぎます。")
    content = path.read_text(encoding="utf-8-sig")
    # python-frontmatterでYAMLを解析し、箇条書き・インライン配列などの
    # 標準的なタグ表現をまとめて扱う。
    post = frontmatter.loads(content)
    metadata = post.metadata
    body = post.content
    raw_tags = metadata.get("tags", [])
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    if not isinstance(raw_tags, (list, tuple, set)):
        raw_tags = []
    tags = []
    for value in raw_tags:
        tag = str(value).strip()
        if tag and tag not in tags:
            tags.append(tag)
    urls = []
    in_comments = False
    for line in body.splitlines():
        # Web ClipperのCommentsセクションはリプライ一覧なので、
        # 見出し以降をすべて画像取得対象から除外する。
        if re.match(r"^\s{0,3}#{1,6}\s+Comments\s*#*\s*$", line, re.IGNORECASE):
            in_comments = True
        if in_comments:
            continue

        # Markdownの引用ブロック内にある画像は引用RT等の画像なので除外する。
        # 「>」の前に空白がある形式や、複数段の引用にも対応する。
        if re.match(r"^\s*>", line):
            continue

        for match in IMAGE_RE.finditer(line):
            url = match.group(1).rstrip(".,;")
            host = (urlparse(url).hostname or "").lower()
            if host in ALLOWED_IMAGE_HOSTS and url not in urls:
                urls.append(url)
    return {
        "title": path.stem,
        "source": str(metadata.get("source", "") or ""),
        "published": str(metadata.get("published", "") or ""),
        "created": str(metadata.get("created", "") or ""),
        "description": str(metadata.get("description", "") or ""),
        "tags": tags,
        "image_urls": urls,
    }


def download_image(url, destination):
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_IMAGE_HOSTS:
        raise ValueError("許可されていない画像URLです。")
    # 以前の正常動作時と同じヘッダーに戻す。
    request = Request(url, headers={"User-Agent": "PicShelf/1.0"})
    total = 0
    with urlopen(request, timeout=30) as response, destination.open("xb") as output:
        final_host = (urlparse(response.geturl()).hostname or "").lower()
        if final_host not in ALLOWED_IMAGE_HOSTS or not response.geturl().startswith("https://"):
            raise ValueError("画像サーバーのリダイレクト先が許可されていません。")
        if response.status != 200:
            raise ValueError(f"画像サーバーがHTTP {response.status}を返しました。")
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
        if not content_type.startswith("image/"):
            raise ValueError("画像以外のデータが返されました。")
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                raise ValueError("画像サイズが100MBを超えています。")
            output.write(chunk)
    return total
