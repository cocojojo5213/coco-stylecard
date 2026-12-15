"""High-level API shared by the CLI and the web server."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from PIL import Image

from . import providers
from .color import Analysis, analyze, describe_stats, select_palette
from .imaging import analysis_pixels, jpeg_base64, open_image, preview_image
from .prompt import build_repair_request, build_request, localized_palette, normalize_card, parse_model_json


@dataclass
class Reference:
    """Local color analysis with an optional ≤1536px RGB preview."""

    width: int
    height: int
    analysis: Analysis
    preview: Image.Image | None
    _model_image: tuple[str, str] | None = field(default=None, repr=False)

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
            "width": self.width,
            "height": self.height,
            "candidates": [c.to_dict() for c in a.candidates],
            "palette": localized_palette(select_palette(a.candidates, count), language),
            "stats": {k: round(v, 4) for k, v in a.stats.items()},
            "labels": describe_stats(a.stats, language),
        }


def load_reference(source, *, max_pixels: int | None = None, with_preview: bool = True) -> Reference:
    """Analyze bytes or a path. Summary-only callers can skip rendering the preview."""
    img = open_image(source, max_pixels=max_pixels)
    return Reference(img.width, img.height, analyze(analysis_pixels(img)), preview_image(img) if with_preview else None)


def extract_style(ref: Reference, cfg: dict, *, count="auto", language: str = "zh", description: str = "",
                  timeout: float = 180, on_retry=None) -> dict:
    """Asks the vision model for a style card grounded in the measurements and candidate colors.
    An unusable answer is sent back once for repair."""
    a = ref.analysis
    request = build_request(
        ref.model_image,
        a.stats,
        a.candidates,
        suggested=select_palette(a.candidates, count),
        description=description,
        language=language,
        count=count,
    )
    started = time.monotonic()
    text = providers.chat(cfg, request, timeout)
    attempts = 1
    try:
        card, palette = normalize_card(parse_model_json(text), a.candidates, a.histogram, count, language=language)
    except ValueError as err:
        if on_retry:
            on_retry(str(err))
        text = providers.chat(cfg, build_repair_request(request, text, str(err)), timeout)
        attempts = 2
        card, palette = normalize_card(parse_model_json(text), a.candidates, a.histogram, count, language=language)
    return {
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
        doc = {k: card[k] for k in ("name", "category", "subcategory", "descriptor", "suitableFor", "variation", "prefix") if card.get(k)}
        if card.get("prefixEn"):
            doc["prefix_en"] = card["prefixEn"]
    doc["palette"] = [{"role": p["role"], "hex": p["hex"], "share": p.get("share")} for p in palette]
    return doc
