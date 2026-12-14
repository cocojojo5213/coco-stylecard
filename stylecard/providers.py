"""Vision-model adapters (OpenAI-compatible, Anthropic, Gemini) built on the standard library.

Requests are provider-neutral: {"system": str, "messages": [{"role", "content": [parts]}]}, where a
part is {"type": "text", "text"} or {"type": "image", "mime", "data" (base64)}.
"""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from .i18n import tr

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com",
}
PROVIDER_LABELS = {"openai": "OpenAI 兼容", "anthropic": "Anthropic", "gemini": "Gemini"}


class ProviderError(Exception):
    def __init__(self, message: str, status: int = 502, upstream_status: int | None = None):
        super().__init__(message)
        self.status = status
        self.upstream_status = upstream_status


def _text_of(message: dict) -> str:
    return "\n".join(p["text"] for p in message["content"] if p["type"] == "text")


def _upstream_message(text: str) -> str:
    try:
        data = json.loads(text)
        err = data[0].get("error") if isinstance(data, list) and data else data.get("error")
        msg = err if isinstance(err, str) else (err or {}).get("message") or data.get("message") or data.get("msg")
        if msg:
            return str(msg)[:500]
    except (ValueError, AttributeError, TypeError):
        pass
    return re.sub(r"\s+", " ", text).strip()[:300]


_HINTS = {
    401: ("。请检查 API Key 是否正确", " Check your API key."),
    403: ("。请检查 API Key 是否有权限使用这个模型", " Check that your key has access to this model."),
    404: ("。请检查 Base URL（通常以 /v1 结尾）和模型名称", " Check the base URL (usually ending in /v1) and model ID."),
    429: ("。请求太频繁或额度不足，请稍后再试", " Check your quota or try again later."),
    503: ("。服务暂时不可用，请稍后重试或换一个模型", " Service unavailable. Try again later or switch models."),
}


_RETRYABLE_STATUS = {502, 503, 504}
RETRY_DELAY = 1.2


def _http(url: str, headers: dict, body: dict | None = None, timeout: float = 180, retries: int = 1) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
        req.add_header("user-agent", "coco-stylecard")
        if body is not None:
            req.add_header("content-type", "application/json")
        for key, value in headers.items():
            if value:
                req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            break
        except urllib.error.HTTPError as err:
            with err:
                text = err.read().decode("utf-8", errors="replace")
            if err.code in _RETRYABLE_STATUS and attempt < retries:
                time.sleep(RETRY_DELAY)
                continue
            status = err.code if err.code in (401, 403) else 502
            hint = _HINTS.get(err.code) or (_HINTS[503] if err.code >= 500 else ("", ""))
            prefix = tr(f"模型接口返回 {err.code}：", f"Provider returned HTTP {err.code}: ")
            message = prefix + (_upstream_message(text) or str(err.reason)) + tr(*hint)
            raise ProviderError(message, status, err.code) from None
        except (TimeoutError, socket.timeout, urllib.error.URLError) as err:
            reason = getattr(err, "reason", err)
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise ProviderError(tr("模型响应超时，请稍后重试或换一个更快的模型",
                                       "The model timed out. Retry or choose a faster model."), 504) from None
            raise ProviderError(tr(f"无法连接模型接口（{reason}），请检查 Base URL、网络或代理设置",
                                   f"Cannot reach the model ({reason}). Check the base URL, network or proxy.")) from None
    try:
        result = json.loads(text)
    except ValueError:
        raise ProviderError(tr("模型接口返回的不是 JSON：", "Expected JSON from the provider: ") + text[:200]) from None
    if not isinstance(result, dict):
        raise ProviderError(tr("模型接口返回的 JSON 格式不正确，请检查接口类型和 Base URL",
                               "Unexpected JSON. Check the provider and base URL."))
    if result.get("error"):
        raise ProviderError(tr("模型接口返回错误：", "Provider error: ") + _upstream_message(text))
    return result


def _strip(url: str, *suffixes: str) -> str:
    url = url.rstrip("/")
    for suffix in suffixes:
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    return url


def _openai_root(cfg: dict) -> str:
    root = _strip(cfg.get("baseUrl") or DEFAULT_BASE_URLS["openai"], "/chat/completions")
    # A bare host such as https://api.example.com almost always serves the API under /v1.
    if urllib.parse.urlparse(root).path in ("", "/"):
        root = root.rstrip("/") + "/v1"
    return root


def _openai(cfg: dict, request: dict):
    root = _openai_root(cfg)
    messages = [{"role": "system", "content": request["system"]}]
    for m in request["messages"]:
        if m["role"] == "assistant":
            messages.append({"role": "assistant", "content": _text_of(m)})
            continue
        parts = [
            {"type": "image_url", "image_url": {"url": f"data:{p['mime']};base64,{p['data']}"}}
            if p["type"] == "image"
            else {"type": "text", "text": p["text"]}
            for p in m["content"]
        ]
        messages.append({"role": "user", "content": parts})
    body = {"model": cfg["model"], "messages": messages}
    if cfg.get("temperature") not in ("", None):
        body["temperature"] = cfg["temperature"]
    headers = {"authorization": f"Bearer {cfg['apiKey']}" if cfg.get("apiKey") else ""}

    def read(data: dict) -> str:
        content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
        if isinstance(content, list):
            return "".join(c.get("text", "") for c in content if isinstance(c, dict))
        return str(content or "")

    return f"{root}/chat/completions", headers, body, read


def _anthropic(cfg: dict, request: dict):
    root = _strip(cfg.get("baseUrl") or DEFAULT_BASE_URLS["anthropic"], "/messages", "/v1")
    messages = []
    for m in request["messages"]:
        if m["role"] == "assistant":
            messages.append({"role": "assistant", "content": _text_of(m)})
            continue
        parts = [
            {"type": "image", "source": {"type": "base64", "media_type": p["mime"], "data": p["data"]}}
            if p["type"] == "image"
            else {"type": "text", "text": p["text"]}
            for p in m["content"]
        ]
        messages.append({"role": "user", "content": parts})
    body = {"model": cfg["model"], "max_tokens": 4096, "system": request["system"], "messages": messages}
    if cfg.get("temperature") not in ("", None):
        body["temperature"] = min(1.0, float(cfg["temperature"]))
    headers = {"x-api-key": cfg.get("apiKey", ""), "anthropic-version": "2023-06-01"}

    def read(data: dict) -> str:
        return "".join(c.get("text", "") for c in data.get("content") or [] if c.get("type") == "text")

    return f"{root}/v1/messages", headers, body, read


def _gemini_root(cfg: dict) -> str:
    return _strip(cfg.get("baseUrl") or DEFAULT_BASE_URLS["gemini"], "/v1beta", "/v1") + "/v1beta"


def _gemini(cfg: dict, request: dict):
    generation = {"responseMimeType": "application/json"}
    if cfg.get("temperature") not in ("", None):
        generation["temperature"] = cfg["temperature"]
    contents = [
        {
            "role": "model" if m["role"] == "assistant" else "user",
            "parts": [
                {"inlineData": {"mimeType": p["mime"], "data": p["data"]}} if p["type"] == "image" else {"text": p["text"]}
                for p in m["content"]
            ],
        }
        for m in request["messages"]
    ]
    body = {"systemInstruction": {"parts": [{"text": request["system"]}]}, "contents": contents, "generationConfig": generation}
    model = urllib.parse.quote(cfg["model"].removeprefix("models/"), safe="")
    headers = {"x-goog-api-key": cfg.get("apiKey", "")}

    def read(data: dict) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise ProviderError(tr("请求被模型拒绝：", "Request declined: ") + str(reason) if reason
                                else tr("模型没有返回结果", "No results from the model."))
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))

    return f"{_gemini_root(cfg)}/models/{model}:generateContent", headers, body, read


_BUILDERS = {"openai": _openai, "anthropic": _anthropic, "gemini": _gemini}


def _without_temperature(body: dict) -> dict | None:
    if "temperature" in body:
        return {k: v for k, v in body.items() if k != "temperature"}
    generation = body.get("generationConfig") or {}
    if "temperature" in generation:
        return {**body, "generationConfig": {k: v for k, v in generation.items() if k != "temperature"}}
    return None


def chat(cfg: dict, request: dict, timeout: float = 180) -> str:
    """Sends a provider-neutral request and returns the reply text."""
    if not cfg.get("model"):
        raise ProviderError(tr("请先在设置里填写模型名称", "Enter a model ID in Settings first."), 400)
    url, headers, body, read = _BUILDERS.get(cfg.get("provider"), _openai)(cfg, request)
    try:
        data = _http(url, headers, body, timeout)
    except ProviderError as err:
        # Some reasoning models reject a custom temperature; retry once without it.
        fallback = _without_temperature(body)
        if err.upstream_status != 400 or fallback is None or "temperature" not in str(err).lower():
            raise
        data = _http(url, headers, fallback, timeout)
    try:
        text = read(data)
    except (AttributeError, TypeError, KeyError, IndexError):
        raise ProviderError(tr("无法读取模型回复，请检查接口类型和模型名称",
                               "Cannot read the model response. Check the provider and model ID.")) from None
    if not text.strip():
        raise ProviderError(tr("模型没有返回内容", "The model response was empty."))
    return text


def list_models(cfg: dict, timeout: float = 30) -> list[str]:
    provider = cfg.get("provider")
    if provider == "anthropic":
        root = _strip(cfg.get("baseUrl") or DEFAULT_BASE_URLS["anthropic"], "/messages", "/v1")
        data = _http(f"{root}/v1/models?limit=1000", {"x-api-key": cfg.get("apiKey", ""), "anthropic-version": "2023-06-01"}, timeout=timeout)
    elif provider == "gemini":
        data = _http(f"{_gemini_root(cfg)}/models?pageSize=1000", {"x-goog-api-key": cfg.get("apiKey", "")}, timeout=timeout)
    else:
        auth = f"Bearer {cfg['apiKey']}" if cfg.get("apiKey") else ""
        data = _http(f"{_openai_root(cfg)}/models", {"authorization": auth}, timeout=timeout)
    items = data.get("models" if provider == "gemini" else "data")
    if not isinstance(items, list):
        raise ProviderError(tr("未找到模型列表，请检查接口类型和 Base URL，或手动填写模型名",
                               "No model list found. Check the provider and base URL or enter a model ID."))
    names = set()
    for item in items:
        if provider == "gemini":
            if not isinstance(item, dict) or "generateContent" not in (item.get("supportedGenerationMethods") or []):
                continue
            name = item.get("name")
        else:
            name = item.get("id") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            name = name.strip()
            names.add(name.removeprefix("models/") if provider == "gemini" else name)
    return sorted(names)
