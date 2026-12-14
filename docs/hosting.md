# Private StyleCard workspace and API

The hosted service is for **one owner**, not public sign-ups. It runs without a browser or GPU on the server. The web app and API work independently and do not read or change your desktop settings.

![StyleCard private sign-in](login.png)

## Deploy with Docker Compose

From the repository root on a machine with Docker Compose v2:

```bash
cp .env.example .env
```

Set the following values in `.env`. Keep this file private. Use different, randomly generated values for the first two settings.

| Variable | Purpose |
| --- | --- |
| `STYLECARD_WEB_PASSWORD` | Required. Password used to sign in to the web workspace. |
| `STYLECARD_API_TOKEN` | Required. A separate token for API clients, using ASCII without spaces. |
| `STYLECARD_PORT` | Optional host port, default `8000`. |
| `STYLECARD_PUBLIC_URL` | For remote access, the exact HTTPS origin you open, e.g. `https://style.example.com`. No path. Leave blank for local testing. |
| `STYLECARD_PROVIDER` | `openai` (default), `anthropic`, or `gemini`. |
| `STYLECARD_BASE_URL` | Optional provider API root. For OpenAI-compatible services a bare host gets `/v1`; custom paths are preserved. |
| `STYLECARD_MODEL` | Vision model ID. Leave blank to run without a model. |
| `STYLECARD_API_KEY` | The provider's key, not the StyleCard API token. A keyless local model needs an explicit base URL reachable from the container. |

```bash
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/healthz
```

Open <http://127.0.0.1:8000> on the Docker host and enter the **web password**. `{"status":"ok"}` means the server is up, not that a model is configured. If you change `.env`, run `docker compose up -d` again to recreate the service with the new environment.

### Access from a phone or another computer

Compose publishes only to the host's loopback interface. For remote access, point a domain at your server, set `STYLECARD_PUBLIC_URL` to its HTTPS origin, and use a TLS reverse proxy on the same host. For example, with Caddy:

```caddyfile
style.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Serve the app at the root of the domain. Preserve the original host and scheme, allow image uploads up to 20 MiB, and allow sufficient time for model responses. If the browser reports an origin mismatch, compare the exact address (including any non-default port) to `STYLECARD_PUBLIC_URL`.

### Without Docker

Set the environment variables above in the process environment. The Python command does **not** load `.env` automatically.

```bash
python -m pip install ".[server]"
python -m uvicorn stylecard.hosted:create_app --factory --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

Use a single worker: browser logins and the short-lived preview cache are in memory. Install a CJK font such as Noto Sans CJK for Chinese PNG labels. The Docker image includes it.

## HTTP API

Use `Authorization: Bearer <STYLECARD_API_TOKEN>` on every request. No login, browser cookie, upload ID or model key is needed. `GET /openapi.json` returns the API schema. In the workspace, the **API** button opens copyable examples for the current host.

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

Set `STYLECARD_API_TOKEN` in your **client** environment. Replace the base URL with your own.

```bash
BASE=http://127.0.0.1:8000

curl --fail-with-body -H "Authorization: Bearer $STYLECARD_API_TOKEN" \
  -H "Content-Type: image/jpeg" --data-binary "@photo.jpg" \
  "$BASE/v1/palette?count=5&language=en"

curl --fail -H "Authorization: Bearer $STYLECARD_API_TOKEN" \
  -H "Content-Type: image/jpeg" --data-binary "@photo.jpg" \
  "$BASE/v1/palette?format=png" -o palette.png
```

To get a model-written style card from Python:

```python
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

request = Request(
    "https://style.example.com/v1/extract?language=bilingual&count=5",
    data=Path("photo.jpg").read_bytes(),
    headers={
        "Authorization": "Bearer " + os.environ["STYLECARD_API_TOKEN"],
        "Content-Type": "image/jpeg",
    },
)
with urlopen(request, timeout=360) as response:
    result = json.load(response)
print(result["card"]["name"])
print(result["prompt_en"])
```

`401` means the StyleCard token is missing or invalid. Check the request for `400`, `413`, `415` or `422`. `503` means no vision model is configured. `502` or `504` indicates a provider error or timeout. Requesting `/v1/extract` a second time, even with a different output format, invokes the model again.

## Storage and lifetime

- API requests are stateless. The service does not write uploaded files to disk. A model provider may have its own retention policy.
- Browser sessions last up to 12 hours. Each keeps at most two analyzed previews in RAM for up to ten minutes. If a preview expires, the open page can re-upload the current image automatically. Signing out releases the session's previews. Restarting the service ends all sessions.
- History remains in that browser after logout. It contains cards and thumbnails, not the original files. On a shared device, clear history before signing out.
