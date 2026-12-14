"""Model settings stored as JSON in the user's config directory (overridable with env vars)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from .i18n import tr
from .providers import DEFAULT_BASE_URLS

DEFAULTS = {"provider": "openai", "baseUrl": "", "apiKey": "", "model": "", "temperature": 0.3}
ENV_OVERRIDES = {
    "provider": "STYLECARD_PROVIDER",
    "baseUrl": "STYLECARD_BASE_URL",
    "apiKey": "STYLECARD_API_KEY",
    "model": "STYLECARD_MODEL",
}


class SettingsError(ValueError):
    pass


def config_path() -> Path:
    if os.environ.get("STYLECARD_CONFIG"):
        return Path(os.environ["STYLECARD_CONFIG"])
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "stylecard" / "config.json"


def read_saved() -> dict:
    try:
        data = json.loads(config_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_config() -> dict:
    cfg = {**DEFAULTS, **read_saved()}
    for key, env in ENV_OVERRIDES.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    if cfg["provider"] not in DEFAULT_BASE_URLS:
        cfg["provider"] = "openai"
    return cfg


def save_config(cfg: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", "utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    tmp.replace(path)


def mask_key(key: str) -> str:
    if not key:
        return ""
    return f"{key[:3]}…{key[-4:]}" if len(key) > 12 else tr("已保存", "Saved")


def public_settings(cfg: dict) -> dict:
    """Settings that are safe to show in the UI: the API key is never included."""
    return {
        "provider": cfg["provider"],
        "baseUrl": cfg["baseUrl"],
        "defaultBaseUrls": DEFAULT_BASE_URLS,
        "model": cfg["model"],
        "temperature": cfg["temperature"],
        "hasKey": bool(cfg["apiKey"]),
        "keyHint": mask_key(cfg["apiKey"]),
        "configPath": str(config_path()),
    }


def apply_settings(changes: dict, current: dict) -> dict:
    """Validates partial settings. An empty apiKey keeps the saved key; clearKey removes it."""
    nxt = dict(current)
    if "provider" in changes:
        if changes["provider"] not in DEFAULT_BASE_URLS:
            raise SettingsError(tr("不支持的接口类型", "Unsupported provider."))
        nxt["provider"] = changes["provider"]
    if "baseUrl" in changes:
        url = str(changes["baseUrl"] or "").strip().rstrip("/")
        if url:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise SettingsError(tr("Base URL 需要以 http:// 或 https:// 开头", "Base URL must start with http:// or https://."))
        nxt["baseUrl"] = url
    if "model" in changes:
        nxt["model"] = str(changes["model"] or "").strip()[:200]
    if "temperature" in changes:
        t = changes["temperature"]
        if t in ("", None):
            nxt["temperature"] = ""
        else:
            try:
                t = float(t)
            except (TypeError, ValueError):
                raise SettingsError(tr("temperature 需要是 0 到 2 之间的数字", "Temperature must be a number from 0 to 2.")) from None
            if not 0 <= t <= 2:
                raise SettingsError(tr("temperature 需要在 0 到 2 之间", "Temperature must be between 0 and 2."))
            nxt["temperature"] = t
    key = changes.get("apiKey")
    if isinstance(key, str) and key.strip():
        nxt["apiKey"] = key.strip()[:1000]
    if changes.get("clearKey") is True:
        nxt["apiKey"] = ""
    return nxt
