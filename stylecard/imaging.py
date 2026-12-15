"""Image loading and preparation (Pillow)."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .i18n import tr

ANALYSIS_MAX = 360
PREVIEW_MAX = 1536
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif"}
EXPORT_SUFFIXES = (".palette.png", ".stylecard.png")


def open_image(source, *, max_pixels: int | None = None) -> Image.Image:
    """Opens bytes or a path, applies the EXIF orientation and decodes the first frame."""
    try:
        with Image.open(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source) as original:
            if max_pixels is not None and original.width * original.height > max_pixels:
                raise ValueError(tr(f"图片尺寸过大，请缩小至 {max_pixels:,} 像素以内",
                                    f"Resize the image to at most {max_pixels:,} pixels."))
            img = ImageOps.exif_transpose(original)
            img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as err:
        raise ValueError(tr("无法读取这张图片，请换成 JPG、PNG 或 WebP 格式",
                            "Cannot read this image. Try a JPEG, PNG or WebP file.")) from err
    return img


def analysis_pixels(img: Image.Image, max_side: int = ANALYSIS_MAX) -> np.ndarray:
    """Sample unblended RGB pixels. Exclude transparency before sampling to retain fine line art."""
    if img.mode == "RGB" and "transparency" not in img.info:
        pixels = np.asarray(img).reshape(-1, 3)
    else:
        rgba = np.asarray(img if img.mode == "RGBA" else img.convert("RGBA")).reshape(-1, 4)
        visible = rgba[:, 3] >= 128
        pixels = rgba[:, :3] if visible.all() else rgba[visible, :3]
    limit = max_side * max_side
    if len(pixels) <= limit:
        return pixels
    # Jitter one sample per equal-area interval so a regular grid cannot alias with stripes.
    offsets = np.arange(limit) + np.random.default_rng(7).random(limit)
    return pixels[(offsets * (len(pixels) / limit)).astype(np.intp)]


def flatten(img: Image.Image, background=(255, 255, 255)) -> Image.Image:
    """RGB copy with any transparency composited onto `background`."""
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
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
    """Ignore generated cards in directories, but honor explicit file arguments."""
    found: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            pattern = "**/*" if recursive else "*"
            found += sorted(
                f for f in p.glob(pattern)
                if f.suffix.lower() in IMAGE_SUFFIXES and not f.name.lower().endswith(EXPORT_SUFFIXES) and f.is_file()
            )
        elif p.is_file():
            found.append(p)
        else:
            raise FileNotFoundError(tr(f"找不到文件或文件夹：{raw}", f"File or directory not found: {raw}"))
    return found
