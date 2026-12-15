# Coco StyleCard personal server

For an API-only instance, scoped access and multi-image requests, see [Agent integration](agents.md).

The server provides a web workspace and two image endpoints. It runs without a browser or GPU on the server, uses in-memory previews and does not read your desktop settings.

**Licensing:** You may self-host for personal or internal work, including paid client projects. Charging for access to the workspace or API, or integrating the software into a commercial offering, requires [prior written permission](../LICENSE).

**There is no login page.** Anyone who can reach the workspace can use it, including your model if you configure one. Keep the default loopback binding. If upgrading from a preview with a login page, put any remote access controls in place before switching.

## Deploy with Docker Compose

From the repository root on a machine with Docker Compose v2, run:

```bash
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/healthz
```

Open <http://127.0.0.1:8000> on the Docker host. Choose **Try a sample image** to check the palette and export a card. No account, password, token or `.env` file is necessary. `{"status":"ok"}` means the service is running; it does not check your model provider.

[See the walkthrough](demo.gif) · [Download the sample](sunset.png) · [View its exported style card](tidal-light.png)

## Optional settings

To add a model, change the port or require an API token, copy `.env.example` to `.env` if you do not already have one. Set just the options you need. Keep this file private.

| Variable | Purpose |
| --- | --- |
| `STYLECARD_PORT` | Host port, default `8000`. |
| `STYLECARD_PUBLIC_URL` | For a private reverse proxy, the exact HTTPS origin you open, e.g. `https://style.example.com`. No path. Leave blank for loopback or a local tunnel. |
| `STYLECARD_API_TOKEN` | Blank by default. Set an ASCII value without spaces to require a Bearer token on `/v1/*` only. This does not restrict the workspace or its internal routes. |
| `STYLECARD_PROVIDER` | `openai` (default), `anthropic`, or `gemini`. |
| `STYLECARD_BASE_URL` | Optional provider API root. For OpenAI-compatible services a bare host gets `/v1`; custom paths are preserved. |
| `STYLECARD_MODEL` | Vision model ID. Leave blank to run without a model. |
| `STYLECARD_API_KEY` | Your model provider's key, separate from the optional Coco StyleCard token. A keyless model needs an explicit base URL reachable from the container. |

After changing `.env`, run `docker compose up -d` to apply the new settings. Desktop model settings are not copied to the server.

## Remote access

For a server you already access through SSH, leave `STYLECARD_PUBLIC_URL` blank. Run this on your **own computer** and keep the terminal open:

```bash
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 user@your-server
```

Open <http://127.0.0.1:8000> on your computer. You can use the same address in scripts without opening the server's port to the internet.

For a phone or a private domain, use a private network or access-controlled HTTPS reverse proxy. Set `STYLECARD_PUBLIC_URL` to the exact address you open, including any non-default port. Forward the whole site to `127.0.0.1:8000` on the server and preserve the original host. Allow uploads up to 20 MiB and sufficient time for model responses. **A hostname or TLS alone does not make a workspace private.**

## Without Docker

Set the environment variables above in the process environment. The Python command does **not** load `.env` automatically.

```bash
python -m pip install ".[server]"
python -m uvicorn stylecard.hosted:create_app --factory --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

Use a single worker so related browser requests reach the same preview cache. Install a CJK font such as Noto Sans CJK for Chinese PNG labels. The Docker image includes it.

## HTTP API

No credentials are needed by default. If you set `STYLECARD_API_TOKEN` on the server, send `Authorization: Bearer <token>` with requests to `/v1/*`. Never use a provider key for this header. `GET /openapi.json` returns the schema. In the workspace, **API** opens copyable examples for the current host and token configuration.

| Method and route | Result |
| --- | --- |
| `POST /v1/palette` | Palette, dimensions, candidates, measurements, labels and prompt. Never calls a vision model. |
| `POST /v1/extract` | Style card, palette, prompt, model name, duration and attempt count. Calls the configured vision model and may consume provider credits. |

Send the **raw image bytes** as `image/jpeg`, `image/png`, another supported image MIME type, or `application/octet-stream`. Do not send a URL, base64, a multipart form or a local path. Maximum size: **20 MiB and 24 million pixels**.

| Query option | Accepted values |
| --- | --- |
| `count` | `auto` (default) or `1` to `8`, limited by the distinct colors available |
| `language` | `zh` (default), `en`, `bilingual` (also returns `prompt_en` in JSON) |
| `format` | `json` (default) or `png` (returns the image directly) |
| `description` | Optional URL-encoded hint for `/v1/extract` only, up to 1,000 characters. Avoid sensitive text in URLs. |

### Examples

From the repository root, use the included image with the default personal server:

```bash
BASE=http://127.0.0.1:8000

curl --fail-with-body -H "Content-Type: image/png" --data-binary "@docs/sunset.png" \
  "$BASE/v1/palette?count=5&language=en"

curl --fail -H "Content-Type: image/png" --data-binary "@docs/sunset.png" \
  "$BASE/v1/palette?format=png&language=en" -o palette.png
```

If you enabled the optional token, add `-H "Authorization: Bearer $STYLECARD_API_TOKEN"` to either command and set the variable in the client environment.

To get a model-written style card from Python, configure a model on the server first:

```python
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

headers = {"Content-Type": "image/png"}
if token := os.getenv("STYLECARD_API_TOKEN"):
    headers["Authorization"] = f"Bearer {token}"
request = Request("http://127.0.0.1:8000/v1/extract?language=bilingual&count=5",
                  data=Path("docs/sunset.png").read_bytes(), headers=headers)
with urlopen(request, timeout=360) as response:
    result = json.load(response)
print(result["card"]["name"])
print(result["prompt_en"])
```

`401` means a required API token is missing or invalid. For `403`, check the host and origin against `STYLECARD_PUBLIC_URL`. Check the request for `400`, `413`, `415` or `422`. `503` means no vision model is configured. `502` or `504` indicates a provider error or timeout. Requesting `/v1/extract` a second time, even with a different output format, invokes the model again.

## Storage and lifetime

- API requests are stateless. The service does not write uploaded files to disk. A model provider may have its own retention policy.
- The workspace keeps up to four analyzed previews in memory, each for at most ten minutes. The open page can re-upload the current image if its preview expires or the service restarts.
- History stays in the current browser. It contains cards and thumbnails, not the original files. On a shared device, use **History → Clear all** when you are finished.
