"""PicShelf thumbnail generation and cache management."""
import os
from pathlib import Path

from PIL import Image, ImageOps


THUMBNAIL_SIZE = (480, 360)


def get_thumbnail_cache_dir():
    configured = os.getenv("PICSHELF_CACHE_DIR")
    if configured:
        base = Path(configured).expanduser().resolve()
    else:
        base = Path(__file__).resolve().parents[2] / "data" / "picshelf_cache"
    path = base / "thumbnails"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_thumbnail_path(image_id, source_path, file_size, modified_at):
    """ファイル情報が一致するキャッシュがあれば再利用し、なければ生成する。"""
    source = Path(source_path).resolve(strict=True)
    stat = source.stat()
    if not source.is_file():
        raise OSError("画像ファイルではありません。")

    # DBに記録された値だけでなく実ファイルの状態も確認する。
    version = f"{stat.st_size}_{stat.st_mtime_ns}"
    cache_dir = get_thumbnail_cache_dir()
    target = cache_dir / f"{int(image_id)}_{version}.jpg"

    if target.is_file():
        return target

    with Image.open(source) as original:
        try:
            original.seek(0)
        except EOFError:
            pass
        image = ImageOps.exif_transpose(original)
        image.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
        if image.mode not in ("RGB", "L"):
            if "A" in image.getbands():
                rgba = image.convert("RGBA")
                background = Image.new("RGBA", rgba.size, "white")
                background.alpha_composite(rgba)
                image = background.convert("RGB")
            else:
                image = image.convert("RGB")
        elif image.mode == "L":
            image = image.convert("RGB")

        temporary = target.with_suffix(".tmp.jpg")
        image.save(temporary, format="JPEG", quality=82, optimize=True)

    # 古いバージョンのキャッシュは新しいものを生成した後に削除する。
    for old in cache_dir.glob(f"{int(image_id)}_*.jpg"):
        if old != target:
            try:
                old.unlink()
            except OSError:
                pass
    temporary.replace(target)
    return target
