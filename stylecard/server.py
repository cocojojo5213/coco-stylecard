"""Local web UI server (standard library only). Binds to 127.0.0.1 and refuses foreign origins."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import secrets
import threading
import traceback
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import BRAND, providers
from .color import coverage, normalize_hex, select_palette
from .config import DEFAULTS, SettingsError, apply_settings, load_config, public_settings, read_saved, save_config
from .evidence import style_evidence
from .extract import Reference, extract_style, load_reference
from .i18n import message_language, tr
from .imaging import png_bytes
from .prompt import LANGUAGES
from .render import render_card

STATIC_DIR = Path(__file__).with_name("static")
HOST = "127.0.0.1"
MAX_IMAGE_BYTES = 60 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)
CARD_FIELDS = ("name", "category", "subcategory", "descriptor", "suitableFor", "variation", "prefix", "prefixEn")


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class ReferenceStore:
    """Keeps the most recent analyses in memory so the UI can refer to them by id."""

    def __init__(self, size: int = 12):
        self._items: OrderedDict[str, Reference] = OrderedDict()
        self._size = size
        self._lock = threading.Lock()

    def add(self, ref: Reference) -> str:
        key = secrets.token_urlsafe(18)
        with self._lock:
            self._items[key] = ref
            while len(self._items) > self._size:
                self._items.popitem(last=False)
        return key

    def get(self, key) -> Reference:
        with self._lock:
            ref = self._items.get(key) if isinstance(key, str) else None
            if ref is None:
                raise HttpError(404, tr("图片已过期，请重新放入图片", "The preview expired. Open the image again."))
            self._items.move_to_end(key)
            return ref

    def discard(self, key: str) -> None:
        with self._lock:
            self._items.pop(key, None)


def analyze_upload(data: bytes | bytearray, count, *, detail=False, joint=1, max_pixels: int | None = None) -> tuple[Reference, dict]:
    """The browser can reattach the exact original without persisting the file."""
    ref = load_reference(data, max_pixels=max_pixels, detail=detail, joint=joint)
    return ref, {**ref.summary(count), "sha256": hashlib.sha256(data).hexdigest()}


def parse_count(value):
    if value in (None, "", "auto"):
        return "auto"
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise HttpError(400, tr("色卡数量无效", "Invalid color count."))
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise HttpError(400, tr("色卡数量无效", "Invalid color count.")) from None
    if not 1 <= n <= 8:
        raise HttpError(400, tr("色卡数量需要在 1 到 8 之间", "Choose between 1 and 8 colors."))
    return n


def _palette(items) -> list[dict]:
    if not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise HttpError(400, tr("色卡无效", "Invalid palette."))
    out = []
    for p in items:
        hex_ = normalize_hex(p.get("hex")) if isinstance(p, dict) else ""
        role = p.get("role") if isinstance(p, dict) else None
        if not hex_ or not isinstance(role, str):
            raise HttpError(400, tr("色卡无效", "Invalid palette."))
        share = p.get("share")
        out.append({"role": role.strip()[:20], "hex": hex_, "share": share if isinstance(share, (int, float)) else 0})
    return out


def reference_action(action: str, ref: Reference, body: dict, cfg: dict | None = None) -> dict | bytes:
    """Browser operations shared by the local and hosted servers. Only extraction needs a model."""
    if action == "palette":
        count = parse_count(body.get("count"))
        return {"palette": select_palette(ref.analysis.candidates, count),
                "styleEvidence": style_evidence(ref.analysis.candidates, ref.visual, count)}
    if action == "locate":
        hex_ = normalize_hex(body.get("hex"))
        if not hex_:
            raise HttpError(400, tr("颜色无效", "Invalid color."))
        candidate = next((c for c in ref.analysis.candidates if c.hex == hex_), None)
        share = candidate.share if candidate else coverage(hex_, ref.analysis.histogram)
        return {"hex": hex_, "share": round(share, 5)}
    if action == "extract" and cfg is not None:
        language = body.get("language") if body.get("language") in LANGUAGES else "zh"
        description = str(body.get("description") or "")[:1000]
        return extract_style(ref, cfg, count=parse_count(body.get("count")), language=language, description=description,
                             joint=body.get("joint", 1))
    if action == "card":
        card = body.get("card") if isinstance(body.get("card"), dict) else None
        if card:
            card = {k: str(card.get(k) or "")[:2000] for k in CARD_FIELDS}
        # An archived card keeps the original measurements until the thumbnail is reanalyzed.
        stats = body.get("archivedStats")
        keys = ("mean_l", "contrast", "mean_c", "warm_share", "cool_share")
        if not isinstance(stats, dict) or not all(isinstance(stats.get(k), (int, float)) and 0 <= stats[k] <= 1 for k in keys):
            stats = ref.analysis.stats
        return png_bytes(render_card(ref.preview, _palette(body.get("palette")), card, stats,
                                     language=body.get("language", "zh")))
    raise HttpError(404, tr("接口不存在", "Unknown endpoint."))


class Handler(BaseHTTPRequestHandler):
    server_version = "Coco-StyleCard"
    store = ReferenceStore()

    def log_message(self, format, *args):  # keep the console quiet
        pass

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def _dispatch(self):
        try:
            with message_language(self.headers.get("Accept-Language", "")):
                self._check_local()
                self._route()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except HttpError as err:
            self._fail(err.status, str(err))
        except providers.ProviderError as err:
            self._fail(err.status, str(err))
        except (SettingsError, ValueError, FileNotFoundError) as err:
            self._fail(400, str(err))
        except Exception:
            traceback.print_exc()
            self._fail(500, "Internal server error")

    def _fail(self, status: int, message: str):
        # Consume an unread body first: on Windows, closing a socket with pending input sends a
        # reset and the client never sees the error response.
        if not getattr(self, "_body_read", False):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if 0 < length <= MAX_IMAGE_BYTES:
                self.rfile.read(length)
        try:
            self._json(status, {"error": message})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _check_local(self):
        # The Host check blocks DNS rebinding; the Origin check stops other websites from
        # spending the saved API key through this server.
        port = self.server.server_address[1]
        allowed = {f"{HOST}:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in allowed:
            raise HttpError(403, "Forbidden host")
        if self.command == "POST" and self.headers.get("Origin") not in {f"http://{h}" for h in allowed}:
            raise HttpError(403, "Forbidden origin")

    def _route(self):
        url = urlparse(self.path)
        route = f"{self.command} {url.path}"
        if route == "GET /api/settings":
            return self._json(200, public_settings(load_config()))
        if route == "POST /api/settings":
            save_config(apply_settings(self._read_json(), {**DEFAULTS, **read_saved()}))
            return self._json(200, public_settings(load_config()))
        if route == "GET /api/models":
            return self._json(200, {"models": providers.list_models(load_config())})
        if route == "POST /api/models":
            cfg = apply_settings(self._read_json(), load_config())
            return self._json(200, {"models": providers.list_models(cfg)})
        if route == "POST /api/analyze":
            count = parse_count(parse_qs(url.query).get("count", ["auto"])[0])
            ref, summary = analyze_upload(self._read_body(MAX_IMAGE_BYTES), count,
                                          joint=int(parse_qs(url.query).get("joint", ["1"])[0]),
                                          detail=parse_qs(url.query).get("detail") == ["true"])
            return self._json(200, {"id": self.store.add(ref), **summary})
        if route in ("POST /api/palette", "POST /api/locate", "POST /api/extract", "POST /api/card"):
            body = self._read_json()
            ref = self.store.get(body.get("id"))
            action = url.path.rsplit("/", 1)[1]
            result = reference_action(action, ref, body, load_config() if action == "extract" else None)
            if isinstance(result, bytes):
                return self._send(200, result, "image/png")
            return self._json(200, result)
        if url.path.startswith("/api/"):
            raise HttpError(404, tr("接口不存在", "Unknown endpoint."))
        if self.command not in ("GET", "HEAD"):
            raise HttpError(405, "Method not allowed")
        return self._static(url.path)

    def _read_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise HttpError(400, tr("Content-Length 无效", "Invalid Content-Length.")) from None
        if length <= 0:
            raise HttpError(400, tr("请求内容为空", "The request body is empty."))
        if length > limit:
            raise HttpError(413, tr("文件太大", "The file is too large."))
        self._body_read = True
        return self.rfile.read(length)

    def _read_json(self) -> dict:
        try:
            data = json.loads(self._read_body(MAX_JSON_BYTES))
        except ValueError:
            raise HttpError(400, tr("请求不是有效的 JSON", "Invalid JSON.")) from None
        if not isinstance(data, dict):
            raise HttpError(400, tr("请求不是有效的 JSON", "Expected a JSON object."))
        return data

    def _static(self, path: str):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        file = (STATIC_DIR / rel).resolve()
        if STATIC_DIR.resolve() not in file.parents or not file.is_file():
            raise HttpError(404, "Not found")
        ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        headers = {"Content-Security-Policy": CSP, "Referrer-Policy": "no-referrer"} if file.suffix == ".html" else {}
        self._send(200, file.read_bytes(), ctype, headers)

    def _json(self, status: int, data: dict):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, ctype: str, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets two servers share a port; keep binding exclusive there.
    allow_reuse_address = os.name != "nt"


def create_server(port: int = 5178, attempts: int = 20) -> Server:
    """Binds to `port` (or the next free one). Port 0 picks any free port."""
    last_error = None
    for candidate in range(port, port + attempts) if port else [0]:
        try:
            return Server((HOST, candidate), Handler)
        except OSError as err:
            last_error = err
    raise OSError(f"找不到可用端口（从 {port} 开始）") from last_error


def serve(port: int = 5178, open_browser: bool = False) -> None:
    server = create_server(port)
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"{BRAND}: {url}\n{tr('按 Ctrl+C 停止。', 'Press Ctrl+C to stop.')}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
