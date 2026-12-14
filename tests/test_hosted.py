import io
import json
import os
import secrets
import threading
import unittest
from http.server import ThreadingHTTPServer
from importlib.util import find_spec
from unittest.mock import patch

from PIL import Image

from .helpers import scene
from .test_server import GOOD, Upstream, png_of

HOSTED = find_spec("fastapi") is not None and find_spec("httpx") is not None
if HOSTED:
    import httpx

    from stylecard.hosted import create_app


@unittest.skipUnless(HOSTED, "install .[server,test] for the private server suite")
class HostedTest(unittest.IsolatedAsyncioTestCase):
    origin = "https://style.example.com"

    @classmethod
    def setUpClass(cls):
        cls.provider = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=cls.provider.serve_forever, daemon=True).start()
        cls.image = png_of(scene())

    @classmethod
    def tearDownClass(cls):
        cls.provider.shutdown()
        cls.provider.server_close()

    def setUp(self):
        Upstream.calls.clear()
        self.addCleanup(Upstream.replies.clear)
        self.env = {
            "STYLECARD_WEB_PASSWORD": secrets.token_urlsafe(),
            "STYLECARD_API_TOKEN": secrets.token_urlsafe(),
            "STYLECARD_PUBLIC_URL": self.origin,
            "STYLECARD_BASE_URL": f"http://127.0.0.1:{self.provider.server_port}",
            "STYLECARD_MODEL": "vision-a",
            "STYLECARD_API_KEY": secrets.token_urlsafe(),
        }
        self.api_headers = {"Authorization": "Bearer " + self.env["STYLECARD_API_TOKEN"], "Content-Type": "image/png"}
        self.web_headers = {"Origin": self.origin}
        self.client = self.new_client()

    def new_client(self, **overrides):
        with patch.dict(os.environ, {**self.env, **overrides}, clear=True):
            app = create_app()
        client = httpx.AsyncClient(base_url=self.origin, transport=httpx.ASGITransport(app))
        self.addAsyncCleanup(client.aclose)
        return client

    async def login(self):
        result = await self.client.post("/api/login", headers=self.web_headers,
                                        json={"password": self.env["STYLECARD_WEB_PASSWORD"]})
        self.assertEqual(result.status_code, 200)
        self.assertIn("HttpOnly", result.headers["set-cookie"])
        self.assertIn("Secure", result.headers["set-cookie"])

    def test_no_shared_or_default_login(self):
        for value in ("", self.env["STYLECARD_WEB_PASSWORD"]):
            with self.assertRaises(RuntimeError):
                self.new_client(STYLECARD_API_TOKEN=value)

    async def test_workspace_login_read_only_settings_and_logout(self):
        self.assertEqual((await self.client.get("/")).headers["location"], "/login")
        self.assertEqual((await self.client.get("/api/settings")).status_code, 401)
        await self.login()
        self.assertEqual((await self.client.get("/")).status_code, 200)
        settings = (await self.client.get("/api/settings")).json()
        self.assertEqual(settings, {"hosted": True, "provider": "openai", "model": "vision-a", "modelReady": True})
        for path in ("/api/settings", "/api/models"):
            result = await self.client.post(path, headers=self.web_headers, json={})
            self.assertEqual(result.status_code, 404)
        self.assertEqual((await self.client.post("/api/logout", headers=self.web_headers)).status_code, 200)
        self.assertTrue((await self.client.get("/api/settings")).json()["loginRequired"])
        self.assertEqual(Upstream.calls, [])

    async def test_browser_can_edit_and_export_without_model(self):
        await self.login()
        headers = {**self.web_headers, "Content-Type": "image/png"}
        data = (await self.client.post("/api/analyze", headers=headers, content=self.image)).json()
        body = {"id": data["id"], "count": 3}
        result = await self.client.post("/api/palette", headers=headers, json=body)
        self.assertEqual(result.status_code, 415)
        result = await self.client.post("/api/palette", headers=self.web_headers, json=body)
        self.assertEqual(len(result.json()["palette"]), 3)
        body.update(result.json())
        result = await self.client.post("/api/card", headers=self.web_headers, json=body)
        self.assertEqual(result.headers["content-type"], "image/png")
        with Image.open(io.BytesIO(result.content)) as image:
            self.assertEqual(image.width, 1600)
        self.assertEqual(Upstream.calls, [])

    async def test_api_is_stateless_and_separate_from_web_login(self):
        await self.login()
        self.assertEqual((await self.client.post("/v1/palette", content=self.image)).status_code, 401)
        await self.client.post("/api/logout", headers=self.web_headers)
        result = await self.client.post("/v1/palette?count=3&language=en", headers=self.api_headers, content=self.image)
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertNotIn("id", data)
        self.assertEqual(len(data["palette"]), 3)
        self.assertTrue(data["prompt"].startswith("Color palette: main"))
        schema = (await self.client.get("/openapi.json", headers=self.api_headers)).json()
        self.assertEqual(set(schema["paths"]), {"/v1/palette", "/v1/extract"})
        self.assertEqual(Upstream.calls, [])

    async def test_extract_uses_server_model_and_returns_bilingual_prompt(self):
        Upstream.replies.append(json.dumps({**GOOD, "prefix_en": "flat shapes"}))
        result = await self.client.post("/v1/extract?language=bilingual&count=4&description=light",
                                        headers=self.api_headers, content=self.image)
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(len(data["palette"]), 4)
        self.assertEqual(data["card"]["name"], GOOD["name"])
        self.assertTrue(data["prompt_en"].startswith("flat shapes\nColor palette:"))
        self.assertEqual(len(Upstream.calls), 1)
        self.assertEqual(Upstream.calls[0]["body"]["model"], "vision-a")
        self.assertIn("light", Upstream.calls[0]["body"]["messages"][1]["content"][1]["text"])

    async def test_palette_only_instance_returns_png_without_model(self):
        client = self.new_client(STYLECARD_MODEL="", STYLECARD_API_KEY="", STYLECARD_BASE_URL="")
        output = await client.post("/v1/palette?format=png", headers=self.api_headers, content=self.image)
        self.assertEqual(output.headers["content-type"], "image/png")
        self.assertTrue(output.content.startswith(b"\x89PNG"))
        missing = await client.post("/v1/extract", headers=self.api_headers, content=self.image)
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(Upstream.calls, [])

    async def test_invalid_inputs_do_not_invoke_provider(self):
        async def post(path="/v1/extract"):
            return await self.client.post(path, headers=self.api_headers, content=self.image)

        self.assertEqual((await post("/v1/extract?count=9")).status_code, 400)
        self.assertEqual((await post("/v1/extract?language=unknown")).status_code, 422)
        with patch("stylecard.hosted.MAX_UPLOAD", 64):
            self.assertEqual((await post()).status_code, 413)
        with patch("stylecard.hosted.MAX_PIXELS", 64):
            self.assertEqual((await post()).status_code, 400)
        self.assertEqual(Upstream.calls, [])
