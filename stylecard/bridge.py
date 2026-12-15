"""Optional stdio MCP bridge. All image paths are relative to a configured folder."""
import base64
import os
from pathlib import Path
from typing import Literal

import httpx
from mcp.server.fastmcp import FastMCP

from .imaging import IMAGE_SUFFIXES

mcp = FastMCP("Coco StyleCard", instructions="Use palettes by default. Model tools send images to a vision provider.")
Language = Literal["zh", "en", "bilingual"]


def read_image(name: str) -> bytes:
    root = Path(os.environ["STYLECARD_IMAGE_ROOT"]).resolve(strict=True)
    path = (root / name).resolve(strict=True)
    if Path(name).is_absolute() or not path.is_relative_to(root) or path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
        raise ValueError("Choose an image relative to STYLECARD_IMAGE_ROOT")
    with path.open("rb") as stream:
        data = stream.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Image exceeds 20 MiB")
    return data


def call(operation, **kwargs):
    url = os.getenv("STYLECARD_SERVER", "http://127.0.0.1:8000").rstrip("/")
    token = os.getenv("STYLECARD_API_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = httpx.request("POST" if kwargs else "GET", f"{url}/v1/{operation}",
                             headers=headers, timeout=420, **kwargs)
    if response.is_error:
        raise ValueError(f"StyleCard HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


@mcp.tool()
def capabilities() -> dict[str, object]:
    """Check server version, image limits and model readiness."""
    return call("capabilities")


@mcp.tool()
def palettes(paths: list[str], detail: bool = False, compact: bool = True, language: Language = "zh",
             count: int | Literal["auto"] = "auto") -> dict[str, object]:
    """Measure 1–4 relative image paths, in order, without a model. Inspect failed and each ok flag."""
    return send_set("batch", paths, detail=detail, compact=compact, language=language, count=count)


def send_set(operation, paths, **options):
    if not (2 if operation == "joint" else 1) <= len(paths) <= 4:
        raise ValueError("Expected up to four images, at least two for joint extraction")
    images = []
    total = 0
    for index, name in enumerate(paths, 1):
        data = read_image(name)
        total += len(data)
        if total > 20 * 1024 * 1024:
            raise ValueError("Combined files exceed 20 MiB")
        images.append({"id": str(index), "data": base64.b64encode(data).decode("ascii")})
    return call(operation, json={"images": images, **options})


@mcp.tool()
def region_palette(path: str, box: tuple[int, int, int, int], detail: bool = True, language: Language = "zh",
                   exclude: list[tuple[int, int, int, int]] | None = None) -> dict[str, object]:
    """Measure a crop without a model. Box is left, top, right, bottom in oriented pixels."""
    params = {"box": ",".join(map(str, box)), "detail": detail, "language": language}
    if exclude:
        params["exclude"] = ";".join(",".join(map(str, rect)) for rect in exclude)
    return call("palette", content=read_image(path), params=params)


def extract(paths: list[str], language: Language = "zh", description: str = "", detail: bool = False) -> dict[str, object]:
    """Send 1–4 images to the server's vision provider. May incur charges. Multiple images produce one shared style."""
    options = dict(language=language, description=description, detail=detail)
    if len(paths) == 1:
        return call("extract", content=read_image(paths[0]), params=options)
    return send_set("joint", paths, **options)


def main():
    if not Path(os.environ.get("STYLECARD_IMAGE_ROOT", "/dev/null")).is_dir() or not os.getenv("STYLECARD_IMAGE_ROOT"):
        raise ValueError("Set STYLECARD_IMAGE_ROOT to a dedicated image folder")
    if os.getenv("STYLECARD_ALLOW_MODEL") == "1":
        mcp.tool()(extract)
    mcp.run()


if __name__ == "__main__":
    main()
