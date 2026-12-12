"""PicShelf thumbnail generation and cache management."""
import os
import tempfile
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

    # 同じ画像への同時リクエストでも一時ファイル名が衝突しないようにする。
    temporary_path = None
    try:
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

            with tempfile.NamedTemporaryFile(
                prefix=f"{int(image_id)}_{version}_",
                suffix=".tmp",
                dir=cache_dir,
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)

            image.save(temporary_path, format="JPEG", quality=82, optimize=True)

        # 先に完成したキャッシュを確定し、その後で古いキャッシュだけを削除する。
        os.replace(temporary_path, target)
        temporary_path = None

        for old in cache_dir.glob(f"{int(image_id)}_*.jpg"):
            if old != target and old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass

        return target
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
