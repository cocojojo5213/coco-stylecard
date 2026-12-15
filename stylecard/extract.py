"""High-level API shared by the CLI and the web server."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import providers
from .evidence import eligible, style_evidence
from .visual import measure_visual, visual_prompt
from .color import Analysis, analyze, describe_stats, select_palette
from .imaging import analysis_pixels, jpeg_base64, open_image, preview_image
from .prompt import STYLE_FIELDS, build_repair_request, build_request, localized_palette, normalize_card, parse_model_json


@dataclass
class Reference:
    """Local color analysis with an optional ≤1536px RGB preview."""

    width: int
    height: int
    analysis: Analysis
    preview: Image.Image | None
    regions: dict | None = None
    _model_image: tuple[str, str] | None = field(default=None, repr=False)
    visual: list[dict] = field(default_factory=list)

    @property
    def model_image(self) -> tuple[str, str]:
        if self._model_image is None:
            if self.preview is None:
                raise ValueError("Style extraction requires a preview.")
            self._model_image = jpeg_base64(self.preview)
        return self._model_image

    def summary(self, count="auto", language: str = "zh") -> dict:
        """JSON-friendly result of the local analysis."""
        a = self.analysis
        return {
            **({"regions": self.regions} if self.regions else {}),
            "visual": self.visual,
            "styleEvidence": style_evidence(a.candidates, self.visual, count, language),
            "width": self.width,
            "height": self.height,
            "candidates": [c.to_dict() for c in a.candidates],
            "palette": localized_palette(select_palette(a.candidates, count), language),
            "stats": {k: round(v, 4) for k, v in a.stats.items()},
            "labels": describe_stats(a.stats, language),
        }


def region_colors(img: Image.Image) -> dict:
    """Representative visible pixels in spatial bands. No invented gradient stops."""
    from .color import rgb_to_hex

    grid = np.asarray(img.convert("RGBA").resize((128, 128), Image.Resampling.NEAREST))
    def representative(region):
        pixels = region[region[..., 3] >= 128, :3].astype(float)
        if not len(pixels):
            return None
        distance = ((pixels - np.median(pixels, axis=0)) ** 2).sum(axis=1)
        return rgb_to_hex(pixels[distance.argmin()].astype(int))

    border = np.ones((128, 128), dtype=bool)
    border[16:-16, 16:-16] = False
    return {"center": representative(grid[32:96, 32:96]), "border": representative(grid[border]),
            "vertical": [representative(band) for band in np.array_split(grid, 5)],
            "horizontal": [representative(band) for band in np.array_split(grid, 5, axis=1)]}


def load_reference(source, *, max_pixels: int | None = None, with_preview: bool = True,
                   box=None, detail: bool = False, joint: int = 1, exclude=()) -> Reference:
    """Analyze bytes or a path. Summary-only callers can skip rendering the preview."""
    img = open_image(source, max_pixels=max_pixels)
    if exclude:
        img = img.convert("RGBA")
        for rect in exclude:
            if len(rect) != 4 or not (0 <= rect[0] < rect[2] <= img.width and 0 <= rect[1] < rect[3] <= img.height):
                raise ValueError("Invalid exclusion / 排除范围超出图片")
            img.paste((0, 0, 0, 0), tuple(rect))
    if box is not None:
        if len(box) != 4 or not (0 <= box[0] < box[2] <= img.width and 0 <= box[1] < box[3] <= img.height):
            raise ValueError("Invalid crop box / 选区超出图片范围")
        img = img.crop(tuple(box))
    return _measure(img, with_preview, detail, joint)


def _measure(img, with_preview, detail, joint):
    pixels = analysis_pixels(img, 720 if detail else 360)
    analysis = analyze(pixels, k=28 if detail else 18, detail=detail)
    if joint == 1:
        profiles = [measure_visual(img, analysis.candidates, detail=detail)]
    else:
        if joint not in (2, 3, 4) or img.size != (1536, 768 if joint == 2 else 1536):
            raise ValueError("Invalid reference grid / 多图布局无效")
        profiles = []
        for i in range(joint):
            x, y = i % 2 * 768, i // 2 * 768
            tile = img.crop((x, y, x + 768, y + 768)).convert("RGBA")
            bounds = tile.getchannel("A").getbbox()
            if not bounds:
                raise ValueError("Empty reference / 参考图为空")
            profile = measure_visual(tile.crop(bounds), analysis.candidates, detail=detail)
            profile["sheetBox"] = [x + bounds[0], y + bounds[1], x + bounds[2], y + bounds[3]]
            profiles.append(profile)
    return Reference(img.width, img.height, analysis, preview_image(img) if with_preview else None,
                     regions=region_colors(img) if detail else None, visual=profiles)


def joint_reference(paths, *, detail=False, max_pixels=None) -> Reference:
    """Build the same two-column transparent grid as the web workspace."""
    if not 2 <= len(paths) <= 4:
        raise ValueError("Choose 2–4 images / 请选择 2 至 4 张图片")
    sheet = Image.new("RGBA", (1536, 768 if len(paths) == 2 else 1536))
    for i, path in enumerate(paths):
        image = open_image(path, max_pixels=max_pixels).convert("RGBA")
        image.thumbnail((768, 768), Image.Resampling.NEAREST, reducing_gap=None)
        x = i % 2 * 768 + (768 - image.width) // 2
        y = i // 2 * 768 + (768 - image.height) // 2
        sheet.paste(image, (x, y))
    return _measure(sheet, True, detail, len(paths))


def extract_style(ref: Reference, cfg: dict, *, count="auto", language: str = "zh", description: str = "",
                  timeout: float = 180, on_retry=None, joint: int = 1) -> dict:
    """Asks the vision model for a style card grounded in the measurements and candidate colors.
    An unusable answer is sent back once for repair."""
    if type(joint) is not int or (ref.visual and joint != len(ref.visual)):
        raise ValueError("Reference count mismatch / 参考图数量不一致")
    a = ref.analysis
    evidence = style_evidence(a.candidates, ref.visual, count, language)
    clean = eligible(a.candidates, ref.visual)
    request = build_request(
        ref.model_image,
        a.stats,
        clean,
        suggested=select_palette(clean, count),
        description=description,
        language=language,
        count=count,
    )
    if joint != 1:
        if joint not in (2, 3, 4) or ref.preview.size != (1536, 768 if joint == 2 else 1536):
            raise ValueError("Invalid reference grid / 多图布局无效")
        content = request["messages"][0]["content"]
        images = []
        for i in range(int(joint)):
            left, top = i % 2 * 768, i // 2 * 768
            mime, data = jpeg_base64(ref.preview.crop((left, top, left + 768, top + 768)))
            images.append({"type": "image", "mime": mime, "data": data})
        content[:1] = images
        request["system"] += (f"\n本次有 {joint} 张独立参考图。忽略白色补边。测量按各图在拼版中可见像素面积汇总。"
                              "逐张比较配色、光影、构图和肌理，prefix 只写共性，differences 字段按图号描述差异。"
                              "若共性有限请明确说明，不要将一张图的特征误判为共同风格。")
    if ref.visual:
        request["messages"][0]["content"][-1]["text"] += visual_prompt(ref.visual)
    request["messages"][0]["content"][-1]["text"] += (
        "\n【配色关系】regionHints 按图列出九宫格位置（从左上到右下 1–9），不能直接当作物体类别。相对主色的明度差、彩度差和面积比。suspectedMarks 是疑似边角标记，"
        "不要将这些颜色作为迁移依据。\n" + json.dumps(evidence, ensure_ascii=False, separators=(",", ":")))

    def parse(text):
        raw = parse_model_json(text)
        # Only honor explicit candidate IDs, never arbitrary model-provided colors.
        marks = raw.get("artifactIds")
        ids = {m for m in marks if isinstance(m, str)} if isinstance(marks, list) else set()
        usable = [c for c in clean if c.id not in ids]
        if not usable:
            raise ValueError("No usable colors remain / 排除干扰后无可用色")
        card, palette = normalize_card(raw, usable, a.histogram, count, language=language,
                                       excluded=[c for c in a.candidates if c not in usable])
        if usable != clean:
            evidence.update(style_evidence(usable, ref.visual, count, language),
                            suspectedMarks=evidence["suspectedMarks"],
                            modelExcluded=[c.hex for c in clean if c.id in ids])
        return card, palette

    started = time.monotonic()
    text = providers.chat(cfg, request, timeout)
    attempts = 1
    try:
        card, palette = parse(text)
    except ValueError as err:
        if on_retry:
            on_retry(str(err))
        text = providers.chat(cfg, build_repair_request(request, text, str(err)), timeout)
        attempts = 2
        card, palette = parse(text)
    return {
        "visual": ref.visual,
        "styleEvidence": evidence,
        "card": card,
        "palette": palette,
        "model": cfg["model"],
        "seconds": round(time.monotonic() - started, 1),
        "attempts": attempts,
    }


def card_document(card: dict | None, palette: list[dict]) -> dict:
    """The exported style card: style fields plus the palette."""
    doc = {}
    if card:
        doc = {k: card[k] for k in ("name", "category", "subcategory", "descriptor", "suitableFor", "variation", "prefix", *STYLE_FIELDS) if card.get(k)}
        if card.get("prefixEn"):
            doc["prefix_en"] = card["prefixEn"]
    doc["palette"] = [{"role": p["role"], "hex": p["hex"], "share": p.get("share")} for p in palette]
    return doc
