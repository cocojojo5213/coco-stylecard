import base64
import hashlib
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from .helpers import BEIGE, NAVY, ORANGE, scene

KEY = "sk-test-1234567890abcdef"
GOOD = {
    "name": "冷蓝平涂",
    "category": "插画",
    "subcategory": "扁平插画",
    "prefix": "扁平插画，冷蓝主色，米色留白，橙色点缀",
    "palette": [
        {"id": "C1", "role": "主色", "hex": NAVY},
        {"role": "纸面留白", "hex": BEIGE},
        {"role": "点缀色", "hex": ORANGE},
        {"role": "编造", "hex": "#00FF00"},
    ],
}


class Upstream(BaseHTTPRequestHandler):
    """Fake provider that records requests and answers in each API's format."""

    calls: list = []
    replies: list = []  # queued reply texts; defaults to GOOD
    model_lists: list = []

    def log_message(self, *args):
        pass

    def _send(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.calls.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        if self.model_lists:
            return self._send(*self.model_lists.pop(0))
        if self.headers.get("Authorization") == "Bearer bad":
            return self._send(401, {"error": {"message": "Invalid API key"}})
        if self.path == "/v1/models":
            return self._send(200, {"data": [{"id": "vision-b"}, {"id": "vision-a"}, {"id": "vision-a"}]})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.calls.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        if self.headers.get("Authorization") == "Bearer bad":
            return self._send(401, {"error": {"message": "Invalid API key"}})
        text = self.replies.pop(0) if self.replies else json.dumps(GOOD, ensure_ascii=False)
        if self.path == "/v1/chat/completions":
            if body["model"] == "no-temp" and "temperature" in body:
                return self._send(400, {"error": {"message": "Unsupported parameter: 'temperature'"}})
            return self._send(200, {"choices": [{"message": {"content": text}}]})
        if self.path == "/v1/messages":
            return self._send(200, {"content": [{"type": "text", "text": text}]})
        if self.path.startswith("/v1beta/models/gem-1:generateContent"):
            return self._send(200, {"candidates": [{"content": {"parts": [{"text": "…", "thought": True}, {"text": text}]}}]})
        self._send(404, {"error": "not found"})


def png_of(pixels) -> bytes:
    img = Image.fromarray(pixels.reshape(250, 400, 4), "RGBA")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env_backup = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("STYLECARD_")}
        os.environ["STYLECARD_CONFIG"] = str(Path(cls.tmp.name) / "config.json")
        from stylecard.server import create_server

        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        cls.upstream_url = f"http://127.0.0.1:{cls.upstream.server_address[1]}"
        cls.server = create_server(0)
        cls.port = cls.server.server_address[1]
        for srv in (cls.upstream, cls.server):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        cls.image_id = None

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.upstream.shutdown()
        cls.server.server_close()
        cls.upstream.server_close()
        os.environ.pop("STYLECARD_CONFIG", None)
        os.environ.update(cls.env_backup)
        cls.tmp.cleanup()

    def request(self, method, path, body=None, *, origin=True, host=None, content_type=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if origin:
            headers["Origin"] = f"http://127.0.0.1:{self.port}"
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif content_type:
            headers["Content-Type"] = content_type
        conn.request(method, path, body=body, headers=headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        if res.getheader("Content-Type", "").startswith("application/json"):
            data = json.loads(data)
        return res.status, res, data

    def save(self, **settings):
        status, _, data = self.request("POST", "/api/settings", settings)
        self.assertEqual(status, 200, data)
        return data

    def analyze(self):
        status, _, data = self.request("POST", "/api/analyze", png_of(scene()), content_type="image/png")
        self.assertEqual(status, 200, data)
        return data

    def use_openai(self, **extra):
        self.save(provider="openai", baseUrl=f"{self.upstream_url}/v1/", apiKey=KEY, model="vision-a", temperature=0.3, **extra)

    def test_static_files_and_traversal(self):
        status, res, body = self.request("GET", "/", origin=False)
        self.assertEqual(status, 200)
        self.assertIn("default-src 'self'", res.getheader("Content-Security-Policy"))
        self.assertIn(b"StyleCard", body)
        for path in ("/../server.py", "/..%2fserver.py", "/%2e%2e/%2e%2e/pyproject.toml", "/missing.js"):
            self.assertEqual(self.request("GET", path, origin=False)[0], 404, path)

    def test_rejects_foreign_hosts_and_origins(self):
        self.assertEqual(self.request("GET", "/api/settings", host="evil.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/settings", {}, origin=False)[0], 403)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/settings", body=b"{}", headers={"Host": f"127.0.0.1:{self.port}", "Origin": "https://evil.example"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()

    def test_settings_never_echo_the_key(self):
        data = self.save(provider="openai", baseUrl=f"{self.upstream_url}/v1/", apiKey=KEY, model="vision-a")
        self.assertTrue(data["hasKey"])
        self.assertEqual(data["baseUrl"], f"{self.upstream_url}/v1")
        self.assertEqual(data["keyHint"], "sk-…cdef")
        self.assertNotIn(KEY[4:-4], json.dumps(data))
        saved = json.loads(Path(os.environ["STYLECARD_CONFIG"]).read_text("utf-8"))
        self.assertEqual(saved["apiKey"], KEY)
        self.assertTrue(self.save(apiKey="")["hasKey"])
        for bad in ({"provider": "nope"}, {"baseUrl": "ftp://x"}, {"temperature": 5}):
            self.assertEqual(self.request("POST", "/api/settings", bad)[0], 400, bad)

    def test_analyze_palette_locate_and_card(self):
        data = self.analyze()
        self.assertEqual(data["sha256"], hashlib.sha256(png_of(scene())).hexdigest())
        self.assertEqual((data["width"], data["height"]), (400, 250))
        roles = {p["role"] for p in data["palette"]}
        self.assertTrue({"主色", "辅助色", "点缀色"} <= roles)
        self.assertIn(data["labels"]["temperature"], ("偏冷", "偏暖", "冷暖均衡", "近中性"))
        status, _, three = self.request("POST", "/api/palette", {"id": data["id"], "count": 3})
        self.assertEqual((status, len(three["palette"])), (200, 3))
        status, _, located = self.request("POST", "/api/locate", {"id": data["id"], "hex": NAVY.lower()})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(located["share"], 0.6, delta=0.02)
        status, res, png = self.request(
            "POST", "/api/card", {"id": data["id"], "palette": data["palette"], "card": {"name": "测试", "prefix": "扁平插画"}}
        )
        self.assertEqual((status, res.getheader("Content-Type")), (200, "image/png"))
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertEqual(Image.open(io.BytesIO(png)).width, 1600)
        self.assertEqual(self.request("POST", "/api/palette", {"id": "nope"})[0], 404)
        self.assertEqual(self.request("POST", "/api/analyze", b"not an image", content_type="image/png")[0], 400)

    def test_manual_candidate_matches_cluster_area_on_a_gradient(self):
        buf = io.BytesIO()
        Image.frombytes("L", (256, 100), bytes(range(256)) * 100).save(buf, "PNG")
        status, _, data = self.request("POST", "/api/analyze", buf.getvalue(), content_type="image/png")
        self.assertEqual(status, 200)
        for swatch in data["candidates"]:
            status, _, result = self.request("POST", "/api/locate", {"id": data["id"], "hex": swatch["hex"].lower()})
            self.assertEqual(status, 200)
            self.assertEqual(result["share"], swatch["share"])
        status, _, result = self.request("POST", "/api/locate", {"id": data["id"], "hex": "#FF0000"})
        self.assertEqual((status, result["share"]), (200, 0))

    def test_extract_with_openai_compatible_api(self):
        self.use_openai()
        image_id = self.analyze()["id"]
        Upstream.calls.clear()
        Upstream.replies[:] = [json.dumps({**GOOD, "prefix_en": "flat shapes"})]
        status, _, result = self.request("POST", "/api/extract", {"id": image_id, "language": "bilingual", "description": "海报"})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["card"]["category"], "2D 绘制与动画")
        self.assertEqual([p["role"] for p in result["palette"]], ["主色", "纸面留白", "点缀色"])
        call = Upstream.calls[-1]
        self.assertEqual(call["headers"]["authorization"], f"Bearer {KEY}")
        self.assertEqual(call["body"]["temperature"], 0.3)
        messages = call["body"]["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("prefix_en", messages[0]["content"])
        image_part, text_part = messages[1]["content"]
        self.assertTrue(image_part["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        jpeg = base64.b64decode(image_part["image_url"]["url"].split(",", 1)[1])
        self.assertEqual(Image.open(io.BytesIO(jpeg)).format, "JPEG")
        self.assertIn("【候选色】", text_part["text"])
        self.assertIn("【图片描述】\n海报", text_part["text"])

    def test_bilingual_repairs_missing_english_once_then_reports_failure(self):
        self.use_openai()
        body = {"id": self.analyze()["id"], "language": "bilingual"}
        Upstream.replies[:] = [json.dumps(GOOD), json.dumps({**GOOD, "prefix_en": "flat shapes"})]
        status, _, result = self.request("POST", "/api/extract", body)
        self.assertEqual((status, result["attempts"], result["card"]["prefixEn"]), (200, 2, "flat shapes"))
        self.assertIn("prefix_en", Upstream.calls[-1]["body"]["messages"][-1]["content"][0]["text"])
        Upstream.calls.clear()
        Upstream.replies[:] = [json.dumps({**GOOD, "prefix_en": value}) for value in (" ", "只有中文")]
        status, _, result = self.request("POST", "/api/extract", body)
        self.assertEqual((status, len(Upstream.calls)), (400, 2))
        self.assertIn("prefix_en", result["error"])

    def test_card_reserves_space_for_explicit_prompt_lines(self):
        data = self.analyze()

        def height(prefix):
            body = {"id": data["id"], "palette": data["palette"], "card": {"prefix": prefix}}
            status, _, png = self.request("POST", "/api/card", body)
            self.assertEqual(status, 200)
            with Image.open(io.BytesIO(png)) as image:
                return image.height

        self.assertGreater(height("flat shapes\nsoft edges"), height("flat shapes, soft edges"))

    def test_temperature_fallback_and_repair_retry(self):
        self.use_openai()
        image_id = self.analyze()["id"]
        self.save(model="no-temp")
        Upstream.calls.clear()
        status, _, result = self.request("POST", "/api/extract", {"id": image_id})
        self.assertEqual(status, 200, result)
        bodies = [c["body"] for c in Upstream.calls]
        self.assertEqual(len(bodies), 2)
        self.assertIn("temperature", bodies[0])
        self.assertNotIn("temperature", bodies[1])

        self.save(model="vision-a")
        Upstream.calls.clear()
        Upstream.replies[:] = ["抱歉，我看不清这张图"]
        status, _, result = self.request("POST", "/api/extract", {"id": image_id})
        self.assertEqual((status, result["attempts"]), (200, 2))
        repair = Upstream.calls[-1]["body"]["messages"]
        self.assertEqual([m["role"] for m in repair[1:]], ["user", "assistant", "user"])
        self.assertIn("无法使用", repair[-1]["content"][0]["text"])

    def test_anthropic_and_gemini_formats(self):
        self.save(provider="anthropic", baseUrl=self.upstream_url, apiKey=KEY, model="claude-x", temperature=0.3)
        image_id = self.analyze()["id"]
        Upstream.calls.clear()
        self.assertEqual(self.request("POST", "/api/extract", {"id": image_id})[0], 200)
        call = Upstream.calls[-1]
        self.assertEqual(call["path"], "/v1/messages")
        self.assertEqual(call["headers"]["x-api-key"], KEY)
        self.assertEqual(call["headers"]["anthropic-version"], "2023-06-01")
        self.assertIn("视觉风格分析师", call["body"]["system"])
        self.assertGreater(call["body"]["max_tokens"], 0)
        self.assertEqual(call["body"]["messages"][0]["content"][0]["source"]["media_type"], "image/jpeg")

        self.save(provider="gemini", baseUrl=self.upstream_url, model="gem-1")
        Upstream.calls.clear()
        status, _, result = self.request("POST", "/api/extract", {"id": image_id})
        self.assertEqual(status, 200, result)
        call = Upstream.calls[-1]
        self.assertEqual(call["headers"]["x-goog-api-key"], KEY)
        self.assertIn("inlineData", call["body"]["contents"][0]["parts"][0])
        self.assertEqual(call["body"]["generationConfig"]["responseMimeType"], "application/json")

    def test_bare_host_gets_v1(self):
        self.save(provider="openai", baseUrl=self.upstream_url, apiKey=KEY, model="vision-a")
        image_id = self.analyze()["id"]
        Upstream.calls.clear()
        self.assertEqual(self.request("POST", "/api/extract", {"id": image_id})[0], 200)
        self.assertEqual(Upstream.calls[-1]["path"], "/v1/chat/completions")
        status, _, data = self.request("GET", "/api/models")
        self.assertEqual((status, data["models"]), (200, ["vision-a", "vision-b"]))

    def test_models_and_upstream_errors(self):
        self.use_openai()
        status, _, data = self.request("GET", "/api/models")
        self.assertEqual((status, data["models"]), (200, ["vision-a", "vision-b"]))
        # Draft POST /api/models must not overwrite saved settings when a draft key fails.
        status, _, data = self.request("POST", "/api/models", {"provider": "openai", "baseUrl": self.upstream_url, "apiKey": "bad"})
        self.assertEqual(status, 401)
        saved = json.loads(Path(os.environ["STYLECARD_CONFIG"]).read_text("utf-8"))
        self.assertEqual(saved["apiKey"], KEY)
        status, _, data = self.request("POST", "/api/models", {"provider": "openai", "baseUrl": self.upstream_url, "apiKey": ""})
        self.assertEqual((status, data["models"]), (200, ["vision-a", "vision-b"]))
        image_id = self.analyze()["id"]
        self.save(apiKey="bad")
        status, _, data = self.request("POST", "/api/extract", {"id": image_id})
        self.assertEqual(status, 401)
        self.assertIn("Invalid API key", data["error"])
        self.save(apiKey=KEY)

    def test_models_validate_success_responses_and_support_string_ids(self):
        self.use_openai()
        self.addCleanup(Upstream.model_lists.clear)
        for body in ({"error": {"message": "model unavailable"}}, [], {"data": "not a list"}):
            with self.subTest(body=body):
                Upstream.model_lists.append((200, body))
                status, _, result = self.request("POST", "/api/models", {})
                self.assertEqual(status, 502)
                self.assertIn("error", result)
        Upstream.model_lists.append((200, {"data": ["vision-b", {"id": "vision-a"}, "vision-b"]}))
        status, _, result = self.request("POST", "/api/models", {})
        self.assertEqual((status, result["models"]), (200, ["vision-a", "vision-b"]))

    @patch("stylecard.providers.RETRY_DELAY", 0)
    def test_transient_provider_error_retries_only_once(self):
        self.use_openai()
        self.addCleanup(Upstream.model_lists.clear)
        for code in (502, 503, 504):
            with self.subTest(code=code):
                Upstream.calls.clear()
                Upstream.model_lists.append((code, {"error": "temporarily unavailable"}))
                self.assertEqual(self.request("POST", "/api/models", {})[0], 200)
                self.assertEqual(len(Upstream.calls), 2)
        Upstream.calls.clear()
        Upstream.model_lists.extend([(503, {"error": "temporarily unavailable"})] * 2)
        self.assertEqual(self.request("POST", "/api/models", {})[0], 502)
        self.assertEqual(len(Upstream.calls), 2)


if __name__ == "__main__":
    unittest.main()
