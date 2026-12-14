"""Image loading and preparation (Pillow)."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

ANALYSIS_MAX = 360
PREVIEW_MAX = 1536
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif"}


def open_image(source) -> Image.Image:
    """Opens bytes or a path, applies the EXIF orientation and decodes the first frame."""
    try:
        img = Image.open(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)
        img = ImageOps.exif_transpose(img)
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as err:
        raise ValueError("无法读取这张图片，请换成 JPG、PNG 或 WebP 格式") from err
    return img


def analysis_pixels(img: Image.Image, max_side: int = ANALYSIS_MAX) -> np.ndarray:
    """RGBA pixels of a box-filtered thumbnail: area averaging creates no new colors at edges."""
    small = img.convert("RGBA")
    small.thumbnail((max_side, max_side), Image.Resampling.BOX)
    return np.asarray(small)


def flatten(img: Image.Image, background=(255, 255, 255)) -> Image.Image:
    """RGB copy with any transparency composited onto `background`."""
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, background)
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        return canvas
    return img.convert("RGB")


def preview_image(img: Image.Image, max_side: int = PREVIEW_MAX) -> Image.Image:
    preview = flatten(img)
    preview.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return preview


def jpeg_base64(img: Image.Image, quality: int = 90) -> tuple[str, str]:
    """(mime, base64) of a JPEG; JPEG is accepted by every vision API."""
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality, optimize=True)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def find_images(paths, recursive: bool = False) -> list[Path]:
    """Expands files and folders into a sorted list of image paths."""
    found: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            pattern = "**/*" if recursive else "*"
            found += sorted(f for f in p.glob(pattern) if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES)
        elif p.is_file():
            found.append(p)
        else:
            raise FileNotFoundError(f"找不到文件或文件夹：{raw}")
    return found
