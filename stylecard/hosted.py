"""Personal FastAPI workspace and image API. Never reads the desktop settings file."""

import asyncio
import json
import os
import secrets
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from . import BRAND, __version__
from .agents import ImageSet, process_set
from .config import DEFAULTS, ENV_OVERRIDES, apply_settings
from .extract import extract_style, load_reference
from .i18n import message_language, tr
from .imaging import png_bytes
from .portrait import available as portrait_available
from .pose import available as pose_available
from .prompt import format_prompt
from .providers import ProviderError
from .render import render_card
from .segmentation import available as segmentation_available
from .server import (
    CSP,
    MAX_JSON_BYTES,
    STATIC_DIR,
    HttpError,
    ReferenceStore,
    analyze_upload,
    parse_count,
    reference_action,
)

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
PREVIEW_SECONDS = 10 * 60
MAX_SET = 28 * 1024 * 1024
MAX_UPLOAD = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000
IMAGE_BODY = {
    "requestBody": {
        "required": True,
        "description": "Raw image bytes, not a path, JSON or a multipart form.",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}
OUTPUTS = {200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}}
Language = Literal["zh", "en", "bilingual"]
Output = Literal["json", "png"]


async def _body(request: Request, limit: int) -> bytearray:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HttpError(413, tr(f"请求内容过大（上限 {limit:,} 字节）", f"Request exceeds {limit:,} bytes."))
        data.extend(chunk)
    if not data:
        raise HttpError(400, tr("请求内容为空", "The request body is empty."))
    return data


async def _json(request: Request) -> dict:
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HttpError(415, tr("需要 application/json", "Use application/json."))
    try:
        data = json.loads(await _body(request, MAX_JSON_BYTES))
    except ValueError:
        raise HttpError(400, tr("请求不是有效的 JSON", "Invalid JSON.")) from None
    if not isinstance(data, dict):
        raise HttpError(400, tr("需要 JSON 对象", "Expected a JSON object."))
    return data


async def _image_body(request: Request) -> bytearray:
    content_type = request.headers.get("content-type", "application/octet-stream").split(";")[0]
    if not content_type.startswith("image/") and content_type != "application/octet-stream":
        raise HttpError(415, tr("请直接发送图片二进制，Content-Type 使用 image/* 或 application/octet-stream",
                                "Send raw image bytes as image/* or application/octet-stream."))
    return await _body(request, MAX_UPLOAD)


def _settings():
    token = os.environ.get("STYLECARD_API_TOKEN", "")
    if not token.isascii() or any(c.isspace() for c in token):
        raise RuntimeError("STYLECARD_API_TOKEN must contain ASCII characters without spaces.")
    site = os.environ.get("STYLECARD_PUBLIC_URL", "").strip().rstrip("/")
    if site:
        parsed = urlsplit(site)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.path or parsed.query or parsed.fragment:
            raise RuntimeError("STYLECARD_PUBLIC_URL must be an origin such as https://style.example.com.")
        if parsed.scheme == "http" and parsed.hostname not in LOCAL_HOSTS:
            raise RuntimeError("Use an HTTPS public URL outside localhost.")
    changes = {key: os.environ[env] for key, env in ENV_OVERRIDES.items() if os.environ.get(env)}
    return token, site, apply_settings(changes, DEFAULTS)


def create_app() -> FastAPI:
    token, site, cfg = _settings()
    api_only = os.getenv("STYLECARD_API_ONLY", "0").lower() in ("1", "true", "yes")
    if api_only and not token:
        raise RuntimeError("API-only mode requires STYLECARD_API_TOKEN")
    palette_token = os.getenv("STYLECARD_PALETTE_TOKEN", "")
    if palette_token and (not api_only or palette_token == token or not palette_token.isascii()
                          or any(c.isspace() for c in palette_token)):
        raise RuntimeError("Use a distinct ASCII palette token without spaces in API-only mode")
    ready = bool(cfg["model"] and (cfg["apiKey"] or cfg["baseUrl"]))
    app = FastAPI(title=BRAND, version=__version__, docs_url=None, redoc_url=None)
    store = ReferenceStore(size=4)
    slots = asyncio.Semaphore(2)
    bearer = HTTPBearer(auto_error=False)
    allowed_hosts = {*LOCAL_HOSTS, urlsplit(site).hostname} if site else set(LOCAL_HOSTS)

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        if api_only and not (request.url.path.startswith("/v1/") or request.url.path in ("/healthz", "/openapi.json")):
            return Response(status_code=404)
        if request.url.hostname not in allowed_hosts:
            return JSONResponse({"error": "Forbidden host"}, status_code=403)
        # Browser uploads must come from our own page. CLI clients don't send Origin.
        origin = request.headers.get("origin")
        if request.method == "POST" and (request.url.path.startswith("/api/") or origin is not None):
            if origin != (site or str(request.base_url).rstrip("/")):
                return JSONResponse({"error": "Unexpected origin. Check STYLECARD_PUBLIC_URL."}, status_code=403)
        with message_language(request.query_params.get("language") or request.headers.get("accept-language", "")):
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(HttpError)
    async def request_error(request: Request, exc: HttpError):
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)

    @app.exception_handler(ValueError)
    async def invalid_input(request: Request, exc: ValueError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(ProviderError)
    async def provider_error(request: Request, exc: ProviderError):
        message = str(exc)
        if cfg["apiKey"]:
            message = message.replace(cfg["apiKey"], "[redacted]")
        return JSONResponse({"error": message}, status_code=504 if exc.status == 504 else 502)

    def require_model():
        if not ready:
            raise HttpError(503, tr("服务器尚未配置视觉模型，仍可使用取色和手动编辑",
                                    "No vision model is configured. Palettes and manual editing are available."))

    async def api_client(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        supplied = credentials.credentials.encode() if credentials else b""
        request.state.palette_only = bool(palette_token and secrets.compare_digest(supplied, palette_token.encode()))
        if request.state.palette_only:
            if request.url.path not in ("/v1/palette", "/v1/batch", "/v1/capabilities"):
                raise HttpError(403, "This token permits offline analysis only")
        elif not secrets.compare_digest(supplied, token.encode()):
            raise HttpError(401, "A valid Coco StyleCard API token is required.")

    api_dependencies = [Depends(api_client)] if token else []

    @app.get("/healthz", include_in_schema=False)
    async def health():
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    async def home():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/styles.css", include_in_schema=False)
    @app.get("/favicon.svg", include_in_schema=False)
    @app.get("/sample.svg", include_in_schema=False)
    @app.get("/app.js", include_in_schema=False)
    @app.get("/i18n.js", include_in_schema=False)
    async def asset(request: Request):
        return FileResponse(STATIC_DIR / request.url.path.rsplit("/", 1)[1])

    @app.get("/api/settings", include_in_schema=False)
    async def public_config():
        return {"hosted": True, "provider": cfg["provider"], "model": cfg["model"],
                "modelReady": ready, "apiTokenRequired": bool(token)}

    @app.post("/api/analyze", include_in_schema=False)
    async def analyze(request: Request, count: str = "auto", detail: bool = False, joint: int = 1):
        limit = parse_count(count)
        async with slots:
            ref, summary = await run_in_threadpool(analyze_upload, await _image_body(request), limit, detail=detail, joint=joint, max_pixels=MAX_PIXELS)
        key = store.add(ref)
        asyncio.get_running_loop().call_later(PREVIEW_SECONDS, store.discard, key)
        return {"id": key, **summary}

    @app.post("/api/{action}", include_in_schema=False)
    async def edit(action: str, request: Request):
        if action not in ("palette", "locate", "card", "extract"):
            raise HttpError(404, tr("接口不存在", "Unknown endpoint."))
        if action == "extract":
            require_model()
        body = await _json(request)
        ref = store.get(body.get("id"))
        async with slots:
            result = await run_in_threadpool(reference_action, action, ref, body, cfg)
        return Response(result, media_type="image/png") if isinstance(result, bytes) else result

    # Unlike the workspace, the API never stores a preview between requests.
    async def convert(request: Request, count: str, language: Language, output: Output, *,
                      detail: bool, box: str | None, exclude: str | None, use_model: bool = False, description: str = ""):
        limit = parse_count(count)
        if use_model:
            require_model()
        async with slots:
            ref = await run_in_threadpool(load_reference, await _image_body(request), max_pixels=MAX_PIXELS,
                                          with_preview=use_model or output == "png", detail=detail,
                                          box=[int(v) for v in box.split(",")] if box is not None else None,
                                          exclude=[[int(v) for v in rect.split(",")] for rect in exclude.split(";")]
                                          if exclude is not None else None)
            if use_model:
                result = await run_in_threadpool(extract_style, ref, cfg, count=limit, language=language,
                                                 description=description)
            else:
                result = await run_in_threadpool(ref.summary, limit, language)
            card, palette = result.get("card"), result["palette"]
            if output == "png":
                def render():
                    return png_bytes(render_card(ref.preview, palette, card, ref.analysis.stats, language=language))

                return Response(await run_in_threadpool(render), media_type="image/png")
        result["prompt"] = format_prompt(card, palette, "en" if language == "en" else "zh")
        if language == "bilingual":
            result["prompt_en"] = format_prompt(card, palette, "en")
        return result

    @app.post("/v1/palette", dependencies=api_dependencies, openapi_extra=IMAGE_BODY, responses=OUTPUTS)
    async def palette(request: Request, count: str = "auto", language: Language = "zh", format: Output = "json",
                      detail: bool = False, box: str | None = None, exclude: str | None = Query(None, max_length=512)):
        """Measure a palette without invoking a model. Count is auto or 1-8."""
        return await convert(request, count, language, format, detail=detail, box=box, exclude=exclude)

    @app.post("/v1/extract", dependencies=api_dependencies, openapi_extra=IMAGE_BODY, responses=OUTPUTS)
    async def extract(request: Request, count: str = "auto", language: Language = "zh", format: Output = "json",
                      detail: bool = False, box: str | None = None, exclude: str | None = Query(None, max_length=512),
                      description: str = Query("", max_length=1000)):
        """Send the image and measurements to the configured vision model. Count is auto or 1-8."""
        return await convert(request, count, language, format, detail=detail, box=box, exclude=exclude,
                             use_model=True, description=description)


    @app.get("/v1/capabilities", dependencies=api_dependencies)
    async def capabilities(request: Request):
        """Inspect limits and model availability without uploading an image."""
        return {"version": __version__, "model_ready": ready and not getattr(request.state, "palette_only", False), "api_only": api_only,
                "visual_schema": 1, "style_evidence": True, "saliency": True, "portrait": portrait_available(), "person_regions": segmentation_available(),
                "visual_study": portrait_available(), "pose": segmentation_available() and pose_available(), "max_pixels": MAX_PIXELS, "max_image_bytes": MAX_UPLOAD, "max_set_bytes": MAX_SET,
                "operations": {"palette": {"model": False}, "extract": {"model": True},
                               "batch": {"model": False, "images": [1, 4]},
                               "joint": {"model": True, "images": [2, 4]}}}

    schema = ImageSet.model_json_schema()
    image_schema = schema.pop("$defs")["ImageInput"]
    schema["properties"]["images"]["items"] = image_schema
    body_spec = {"requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}}

    async def image_set(request, joint):
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HttpError(415, "Expected application/json")
        if joint:
            require_model()
        async with slots:
            data = await _body(request, MAX_SET)
            try:
                batch = await run_in_threadpool(ImageSet.model_validate_json, data)
            except ValidationError as exc:
                issue = exc.errors(include_input=False)[0]
                raise HttpError(422, f"Invalid request at {issue['loc']}: {issue['type']}") from None
            del data
            parse_count(batch.count)
            if len({i.id for i in batch.images}) != len(batch.images):
                raise HttpError(422, "Image ids must be unique")
            if joint and len(batch.images) < 2:
                raise HttpError(422, "Joint extraction needs 2–4 images")
            return await run_in_threadpool(process_set, batch, cfg if joint else None, MAX_PIXELS, MAX_UPLOAD)

    @app.post("/v1/batch", dependencies=api_dependencies, openapi_extra=body_spec)
    async def batch(request: Request):
        """Offline palettes in input order. Inspect each ok field for partial failures."""
        return await image_set(request, False)

    @app.post("/v1/joint", dependencies=api_dependencies, openapi_extra=body_spec)
    async def joint(request: Request):
        """Send 2–4 references to the configured model for one shared style."""
        return await image_set(request, True)

    return app
