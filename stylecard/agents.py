"""Stateless, bounded image sets for the hosted API."""
import base64
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import __version__
from .extract import extract_style, joint_reference, load_reference
from .prompt import format_prompt


class ImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1, max_length=128)
    data: str = Field(description="Standard base64 image bytes without a data URL prefix")


class ImageSet(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    images: list[ImageInput] = Field(min_length=1, max_length=4)
    count: int | Literal["auto"] = "auto"
    detail: bool = False
    compact: bool = True
    language: Literal["zh", "en", "bilingual"] = "zh"
    description: str = Field(default="", max_length=1000)


def decode(item, limit):
    try:
        data = base64.b64decode(item.data, validate=True)
    except ValueError:
        raise ValueError("Invalid base64 image") from None
    if len(data) > limit:
        raise ValueError("Image exceeds upload limit")
    return data


def process_set(batch, cfg, max_pixels, limit):
    """Only the explicit joint route supplies a model configuration."""
    ids = [item.id for item in batch.images]
    result = {"version": __version__, "model_requested": cfg is not None}
    if cfg is not None:
        ref = joint_reference([decode(i, limit) for i in batch.images], detail=batch.detail, max_pixels=max_pixels)
        output = extract_style(ref, cfg, count=batch.count, language=batch.language,
                               description=batch.description, joint=len(ids))
        output["prompt"] = format_prompt(output["card"], output["palette"], batch.language)
        if batch.language == "bilingual":
            output["prompt_en"] = format_prompt(output["card"], output["palette"], "en")
        return {**result, "ids": ids, **output}

    rows = []
    for item in batch.images:
        try:
            ref = load_reference(decode(item, limit), max_pixels=max_pixels, detail=batch.detail, with_preview=False)
            summary = ref.summary(batch.count, batch.language)
            if batch.compact:
                summary.pop("candidates")
                summary.pop("stats")
            rows.append({"id": item.id, "ok": True, **summary})
        except (ValueError, OSError) as exc:
            rows.append({"id": item.id, "ok": False, "code": "invalid_image", "error": str(exc)})
    return {**result, "results": rows, "failed": sum(not row["ok"] for row in rows)}
