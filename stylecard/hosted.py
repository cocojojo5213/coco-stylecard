"""Private, single-owner FastAPI service. Never reads the desktop settings file."""

import asyncio
import json
import os
import secrets
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

from . import __version__
from .config import DEFAULTS, ENV_OVERRIDES, apply_settings
from .extract import extract_style, load_reference
from .imaging import png_bytes
from .prompt import format_prompt
from .providers import ProviderError
from .render import render_card
from .server import CSP, MAX_JSON_BYTES, STATIC_DIR, HttpError, ReferenceStore, parse_count, reference_action

COOKIE = "stylecard_session"
SESSION_SECONDS = 12 * 3600
PREVIEW_SECONDS = 10 * 60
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
            raise HttpError(413, f"请求内容过大（上限 {limit:,} 字节）")
        data.extend(chunk)
    if not data:
        raise HttpError(400, "请求内容为空")
    return data


async def _json(request: Request, limit: int = MAX_JSON_BYTES) -> dict:
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HttpError(415, "需要 application/json")
    try:
        data = json.loads(await _body(request, limit))
    except ValueError:
        raise HttpError(400, "请求不是有效的 JSON") from None
    if not isinstance(data, dict):
        raise HttpError(400, "需要 JSON 对象")
    return data


async def _image(request: Request):
    content_type = request.headers.get("content-type", "application/octet-stream").split(";")[0]
    if not content_type.startswith("image/") and content_type != "application/octet-stream":
        raise HttpError(415, "请直接发送图片二进制，Content-Type 使用 image/* 或 application/octet-stream")
    data = await _body(request, MAX_UPLOAD)
    return await run_in_threadpool(load_reference, data, max_pixels=MAX_PIXELS)


def _settings():
    password = os.environ.get("STYLECARD_WEB_PASSWORD", "")
    token = os.environ.get("STYLECARD_API_TOKEN", "")
    if not password.strip() or not token.strip() or password == token:
        raise RuntimeError("Set distinct, non-empty STYLECARD_WEB_PASSWORD and STYLECARD_API_TOKEN values.")
    if not token.isascii() or any(c.isspace() for c in token):
        raise RuntimeError("STYLECARD_API_TOKEN must contain ASCII characters without spaces.")
    site = os.environ.get("STYLECARD_PUBLIC_URL", "").strip().rstrip("/")
    if site:
        parsed = urlsplit(site)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.path or parsed.query or parsed.fragment:
            raise RuntimeError("STYLECARD_PUBLIC_URL must be an origin such as https://style.example.com.")
        if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise RuntimeError("Use an HTTPS public URL outside localhost.")
    changes = {key: os.environ[env] for key, env in ENV_OVERRIDES.items() if os.environ.get(env)}
    return password.encode(), token, site, apply_settings(changes, DEFAULTS)


def create_app() -> FastAPI:
    password, token, site, cfg = _settings()
    ready = bool(cfg["model"] and (cfg["apiKey"] or cfg["baseUrl"]))
    app = FastAPI(title="StyleCard", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    sessions: dict[str, ReferenceStore] = {}
    slots = asyncio.Semaphore(2)
    bearer = HTTPBearer(auto_error=False)

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(HttpError)
    async def request_error(request: Request, exc: HttpError):
        headers = {}
        payload = {"error": str(exc)}
        if exc.status == 401 and not request.url.path.startswith("/api/"):
            headers["WWW-Authenticate"] = "Bearer"
        elif exc.status == 401 and request.url.path != "/api/login":
            payload["loginRequired"] = True
        return JSONResponse(payload, status_code=exc.status, headers=headers)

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
            raise HttpError(503, "服务器尚未配置视觉模型，仍可使用取色和手动编辑")

    def require_origin(request: Request):
        origin = site or str(request.base_url).rstrip("/")
        if request.headers.get("origin") != origin:
            raise HttpError(403, "网页来源不匹配，请检查 STYLECARD_PUBLIC_URL")

    async def browser(request: Request) -> ReferenceStore:
        if request.method == "POST":
            require_origin(request)
        store = sessions.get(request.cookies.get(COOKIE))
        if store is None:
            raise HttpError(401, "登录已过期，请重新登录")
        return store

    async def api_client(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not credentials or not secrets.compare_digest(credentials.credentials.encode(), token.encode()):
            raise HttpError(401, "需要有效的 StyleCard API Token")

    def revoke(sid: str):
        store = sessions.pop(sid, None)
        if store is not None:
            store.clear()

    @app.get("/healthz", include_in_schema=False)
    async def health():
        return {"status": "ok"}

    @app.get("/login", include_in_schema=False)
    async def login_page(request: Request):
        if request.cookies.get(COOKIE) in sessions:
            return RedirectResponse("/", 303)
        return FileResponse(STATIC_DIR / "login.html")

    @app.get("/styles.css", include_in_schema=False)
    @app.get("/favicon.svg", include_in_schema=False)
    @app.get("/login-art.svg", include_in_schema=False)
    @app.get("/login.js", include_in_schema=False)
    async def asset(request: Request):
        return FileResponse(STATIC_DIR / request.url.path.rsplit("/", 1)[1])

    @app.post("/api/login", include_in_schema=False)
    async def login(request: Request):
        require_origin(request)
        value = (await _json(request, 4096)).get("password")
        if not isinstance(value, str) or not secrets.compare_digest(value.encode(), password):
            raise HttpError(401, "访问密码不正确")
        revoke(request.cookies.get(COOKIE, ""))
        if len(sessions) >= 8:
            revoke(next(iter(sessions)))
        sid = secrets.token_urlsafe(32)
        sessions[sid] = ReferenceStore(size=2)
        asyncio.get_running_loop().call_later(SESSION_SECONDS, revoke, sid)
        response = JSONResponse({"ok": True})
        response.set_cookie(COOKIE, sid, max_age=SESSION_SECONDS, httponly=True, samesite="strict",
                            secure=site.startswith("https://") if site else request.url.scheme == "https")
        return response

    @app.post("/api/logout", include_in_schema=False)
    async def logout(request: Request):
        require_origin(request)
        revoke(request.cookies.get(COOKIE, ""))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE)
        return response

    @app.get("/", include_in_schema=False)
    async def home(request: Request):
        if request.cookies.get(COOKIE) not in sessions:
            return RedirectResponse("/login", 303)
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/app.js", dependencies=[Depends(browser)], include_in_schema=False)
    async def script():
        return FileResponse(STATIC_DIR / "app.js", media_type="text/javascript")

    @app.get("/api/settings", dependencies=[Depends(browser)], include_in_schema=False)
    async def public_config():
        return {"hosted": True, "provider": cfg["provider"], "model": cfg["model"], "modelReady": ready}

    @app.post("/api/analyze", include_in_schema=False)
    async def analyze(request: Request, count: str = "auto", store: ReferenceStore = Depends(browser)):
        limit = parse_count(count)
        async with slots:
            ref = await _image(request)
            summary = await run_in_threadpool(ref.summary, limit)
        key = store.add(ref)
        asyncio.get_running_loop().call_later(PREVIEW_SECONDS, store.discard, key)
        return {"id": key, **summary}

    @app.post("/api/{action}", include_in_schema=False)
    async def edit(action: str, request: Request, store: ReferenceStore = Depends(browser)):
        if action not in ("palette", "locate", "card", "extract"):
            raise HttpError(404, "接口不存在")
        if action == "extract":
            require_model()
        body = await _json(request)
        ref = store.get(body.get("id"))
        async with slots:
            result = await run_in_threadpool(reference_action, action, ref, body, cfg)
        return Response(result, media_type="image/png") if isinstance(result, bytes) else result

    # API calls are independent of browser sessions: no upload IDs, cookies or retained previews.
    async def convert(request: Request, count: str, language: Language, output: Output, *,
                      use_model: bool = False, description: str = ""):
        limit = parse_count(count)
        if use_model:
            require_model()
        async with slots:
            ref = await _image(request)
            if use_model:
                result = await run_in_threadpool(extract_style, ref, cfg, count=limit, language=language,
                                                 description=description)
            else:
                result = await run_in_threadpool(ref.summary, limit)
            card, palette = result.get("card"), result["palette"]
            if output == "png":
                def render():
                    return png_bytes(render_card(ref.preview, palette, card, ref.analysis.stats))

                return Response(await run_in_threadpool(render), media_type="image/png")
        result["prompt"] = format_prompt(card, palette, "en" if language == "en" else "zh")
        if language == "bilingual":
            result["prompt_en"] = format_prompt(card, palette, "en")
        return result

    @app.post("/v1/palette", dependencies=[Depends(api_client)], openapi_extra=IMAGE_BODY, responses=OUTPUTS)
    async def palette(request: Request, count: str = "auto", language: Language = "zh", format: Output = "json"):
        """Measure a palette without invoking a model. Count is auto or 1-8."""
        return await convert(request, count, language, format)

    @app.post("/v1/extract", dependencies=[Depends(api_client)], openapi_extra=IMAGE_BODY, responses=OUTPUTS)
    async def extract(request: Request, count: str = "auto", language: Language = "zh", format: Output = "json",
                      description: str = Query("", max_length=1000)):
        """Send the image and measurements to the configured vision model. Count is auto or 1-8."""
        return await convert(request, count, language, format, use_model=True, description=description)

    @app.get("/openapi.json", include_in_schema=False)
    async def schema(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if request.cookies.get(COOKIE) not in sessions:
            await api_client(credentials)
        return app.openapi()

    return app
