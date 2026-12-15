"""Renders a shareable palette card: reference image, swatches, style name and prompt."""

from __future__ import annotations

import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import BRAND
from .color import hex_to_oklab, measurement_line

WIDTH = 1600
SCALE = 2  # draw at 2x and downsample for smooth edges
BACKGROUND = (250, 249, 246)
INK = (31, 35, 40)
MUTED = (107, 111, 118)
FAINT = (138, 142, 149)

_FONT_FILES = {
    "regular": ["msyh.ttc", "PingFang.ttc", "Hiragino Sans GB.ttc", "NotoSansCJK-Regular.ttc",
                "NotoSansCJKsc-Regular.otf", "NotoSansSC-VF.ttf", "wqy-microhei.ttc", "simhei.ttf", "DejaVuSans.ttf"],
    "bold": ["msyhbd.ttc", "PingFang.ttc", "Hiragino Sans GB.ttc", "NotoSansCJK-Bold.ttc",
             "NotoSansCJKsc-Bold.otf", "NotoSansSC-VF.ttf", "wqy-microhei.ttc", "simhei.ttf", "DejaVuSans-Bold.ttf"],
    "mono": ["consola.ttf", "Menlo.ttc", "SFNSMono.ttf", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf"],
}
_ENV_FONTS = {"regular": "STYLECARD_FONT", "bold": "STYLECARD_FONT_BOLD", "mono": "STYLECARD_FONT_MONO"}
_TOKEN = re.compile(r"[\u2e80-\u9fff\u3000-\u303f\uff00-\uffef]|[^\s\u2e80-\u9fff\u3000-\u303f\uff00-\uffef]+\s*|\s+")


def _font_dirs() -> list[Path]:
    if sys.platform == "win32":
        windir = Path(os.environ.get("WINDIR", "C:/Windows"))
        local = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
        return [windir / "Fonts", local]
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"),
                Path("/Library/Fonts"), Path.home() / "Library" / "Fonts"]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local/share/fonts", Path.home() / ".fonts"]


@lru_cache(maxsize=None)
def _font_path(kind: str) -> str | None:
    override = os.environ.get(_ENV_FONTS[kind])
    if override and Path(override).is_file():
        return override
    dirs = [d for d in _font_dirs() if d.is_dir()]
    for name in _FONT_FILES[kind]:
        for d in dirs:
            if (d / name).is_file():
                return str(d / name)
            if sys.platform.startswith("linux"):
                hit = next(d.rglob(name), None)
                if hit:
                    return str(hit)
    return None


@lru_cache(maxsize=64)
def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    path = _font_path(kind)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def _wrap(text: str, font, width: float, max_lines: int) -> list[str]:
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for token in _TOKEN.findall(paragraph):
            if line.strip() and font.getlength(line + token) > width:
                lines.append(line.rstrip())
                line = ""
                token = token.lstrip()
            line += token
        if line.strip():
            lines.append(line.rstrip())
        if len(lines) > max_lines:
            break
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] += "…"
    return [_fit(line, font, width) for line in lines]


def _fit(text: str, font, width: float) -> str:
    text = " ".join(str(text).splitlines())
    if font.getlength(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.getlength(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def _share(v: float) -> str:
    if v >= 0.1:
        return f"{v * 100:.0f}%"
    return f"{v * 100:.1f}%" if v >= 0.001 else (f"{v * 100:.2f}%" if v > 0 else "")


def render_card(image: Image.Image, palette: list[dict], card: dict | None = None, stats: dict | None = None,
                *, language: str = "zh") -> Image.Image:
    s = SCALE
    w, pad = WIDTH * s, 72 * s
    inner = w - 2 * pad
    k = min(inner / image.width, 860 * s / image.height, 1.5 * s)
    img_w, img_h = round(image.width * k), round(image.height * k)
    f_title, f_sub, f_body = _font("bold", 52 * s), _font("regular", 28 * s), _font("regular", 30 * s)
    f_role, f_hex, f_small = _font("bold", 28 * s), _font("mono", 26 * s), _font("regular", 24 * s)
    prefix_lines = _wrap(card["prefix"], f_body, inner, 4) if card and card.get("prefix") else []
    sw_h = 220 * s
    height = pad + img_h + 64 * s + 66 * s + 70 * s + sw_h + 118 * s
    height += (24 * s + len(prefix_lines) * 46 * s) if prefix_lines else 0
    height += 64 * s + pad

    canvas = Image.new("RGB", (w, height), BACKGROUND)
    draw = ImageDraw.Draw(canvas)
    x0, y = (w - img_w) // 2, pad
    mask = Image.new("L", (img_w, img_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img_w - 1, img_h - 1), radius=20 * s, fill=255)
    canvas.paste(image.convert("RGB").resize((img_w, img_h), Image.Resampling.LANCZOS), (x0, y), mask)

    y += img_h + 64 * s
    title = (card or {}).get("name") or ("Color palette" if language == "en" else "色卡")
    draw.text((pad, y), _fit(title, f_title, inner), font=f_title, fill=INK)
    y += 66 * s
    subtitle = "Measured from image pixels" if language == "en" else "像素实测色卡"
    if card:
        subtitle = " · ".join(v for v in (card.get("category"), card.get("subcategory")) if v) or subtitle
    draw.text((pad, y), _fit(subtitle, f_sub, inner), font=f_sub, fill=MUTED)
    y += 70 * s

    n = max(1, len(palette))
    gap = (14 if n > 6 else 20) * s
    sw_w = (inner - gap * (n - 1)) / n
    for i, p in enumerate(palette):
        x = pad + i * (sw_w + gap)
        draw.rounded_rectangle((x, y, x + sw_w, y + sw_h), radius=18 * s, fill=p["hex"], outline=(226, 223, 216), width=2 * s)
        share = _share(p.get("share") or 0)
        if share:
            light = (hex_to_oklab(p["hex"])[0]) > 0.68
            draw.text((x + 16 * s, y + sw_h - 44 * s), share, font=f_small, fill=(60, 60, 60) if light else (245, 245, 245))
        draw.text((x, y + sw_h + 18 * s), _fit(p["role"], f_role, sw_w), font=f_role, fill=INK)
        draw.text((x, y + sw_h + 58 * s), p["hex"], font=f_hex, fill=MUTED)
    y += sw_h + 118 * s

    if prefix_lines:
        y += 24 * s
        for line in prefix_lines:
            draw.text((pad, y), line, font=f_body, fill=(51, 55, 61))
            y += 46 * s

    y = height - pad - 30 * s
    f_brand = _font("bold", 24 * s)
    brand_x = w - pad - f_brand.getlength(BRAND)
    if stats:
        summary = _fit(measurement_line(stats, language), f_small, brand_x - pad - 24 * s)
        draw.text((pad, y), summary, font=f_small, fill=FAINT)
    draw.text((brand_x, y), BRAND, font=f_brand, fill=FAINT)
    return canvas.resize((WIDTH, round(height / s)), Image.Resampling.LANCZOS)
