import base64
import hashlib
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


@unittest.skipUnless(HOSTED, "install .[server,test] for the hosted server suite")
class HostedTest(unittest.IsolatedAsyncioTestCase):
    async def test_palette_scope(self):
        client = self.new_client(STYLECARD_API_ONLY="1", STYLECARD_API_TOKEN="full", STYLECARD_PALETTE_TOKEN="offline")
        headers = {"Authorization": "Bearer offline"}
        info = (await client.get("/v1/capabilities", headers=headers)).json()
        self.assertFalse(info["model_ready"])
        for route in ("extract", "joint"):
            self.assertEqual((await client.post("/v1/" + route, headers=headers)).status_code, 403)
        self.assertEqual((await client.post("/v1/palette", headers=headers, content=self.image)).status_code, 200)
        self.assertEqual(Upstream.calls, [])

    async def test_agent_api(self):
        client = self.new_client(STYLECARD_API_ONLY="1", STYLECARD_API_TOKEN="test")
        headers = {"Authorization": "Bearer test"}
        for path in ("/", "/api/settings"):
            self.assertEqual((await client.get(path)).status_code, 404)
        self.assertEqual((await client.get("/v1/capabilities")).status_code, 401)
        info = (await client.get("/v1/capabilities", headers=headers)).json()
        self.assertTrue(info["api_only"])
        good = {"id": "a", "data": base64.b64encode(self.image).decode()}
        body = {"images": [good, {"id": "b", "data": "!"}]}
        for path in ("/v1/batch", "/v1/joint"):
            self.assertEqual((await client.post(path, json=body)).status_code, 401)
        result = (await client.post("/v1/batch", headers=headers, json=body)).json()
        self.assertEqual(result["failed"], 1)
        self.assertEqual([r["ok"] for r in result["results"]], [True, False])
        self.assertNotIn("stats", result["results"][0])
        self.assertEqual(len(result["results"][0]["visual"][0]["grid"]), 9)
        self.assertEqual((await client.post("/v1/joint", headers=headers, json=body)).status_code, 400)
        for invalid in ([], [good, good], [good] * 5, [{"id": "x", "url": "invalid"}]):
            response = await client.post("/v1/batch", headers=headers, json={"images": invalid})
            self.assertEqual(response.status_code, 422)
        self.assertEqual(Upstream.calls, [])
        body["images"][1]["data"] = good["data"]
        result = (await client.post("/v1/joint", headers=headers, json=body)).json()
        self.assertEqual(result["ids"], ["a", "b"])
        self.assertEqual(len(Upstream.calls), 1)
        parts = Upstream.calls[0]["body"]["messages"][1]["content"]
        self.assertEqual([p["type"] for p in parts], ["image_url", "image_url", "text"])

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
            "STYLECARD_PUBLIC_URL": self.origin,
            "STYLECARD_BASE_URL": f"http://127.0.0.1:{self.provider.server_port}",
            "STYLECARD_MODEL": "vision-a",
            "STYLECARD_API_KEY": secrets.token_urlsafe(),
        }
        self.api_headers = {"Content-Type": "image/png"}
        self.web_headers = {"Origin": self.origin}
        self.client = self.new_client()

    def new_client(self, **overrides):
        with patch.dict(os.environ, {**self.env, **overrides}, clear=True):
            app = create_app()
        client = httpx.AsyncClient(base_url=self.origin, transport=httpx.ASGITransport(app))
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_zero_config_workspace_and_api(self):
        with patch.dict(os.environ, {}, clear=True):
            app = create_app()
        async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", transport=httpx.ASGITransport(app)) as client:
            home = await client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn('id="dropzone"', home.text)
            self.assertNotIn("set-cookie", home.headers)
            for asset in ("app.js", "i18n.js", "sample.svg"):
                self.assertEqual((await client.get("/" + asset)).status_code, 200)
            result = await client.post("/v1/palette", headers=self.api_headers, content=self.image)
            self.assertEqual(result.status_code, 200)
            schema = (await client.get("/openapi.json")).json()
            self.assertEqual(schema["info"]["title"], "Coco StyleCard")
            self.assertNotIn("security", schema["paths"]["/v1/palette"]["post"])
        self.assertEqual(Upstream.calls, [])

    async def test_optional_token_applies_only_to_programmatic_api(self):
        token = secrets.token_urlsafe()
        client = self.new_client(STYLECARD_API_TOKEN=token)
        self.assertEqual((await client.get("/")).status_code, 200)
        settings = await client.get("/api/settings")
        self.assertTrue(settings.json()["apiTokenRequired"])
        self.assertNotIn(token, settings.text)
        schema = (await client.get("/openapi.json")).json()
        self.assertTrue(schema["paths"]["/v1/palette"]["post"]["security"])
        for path in ("/v1/palette", "/v1/extract"):
            self.assertEqual((await client.post(path, content=self.image)).status_code, 401)
        headers = {**self.api_headers, "Authorization": "Bearer " + token}
        result = await client.post("/v1/palette", headers=headers, content=self.image)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Upstream.calls, [])

    async def test_settings_remain_read_only(self):
        settings = (await self.client.get("/api/settings")).json()
        self.assertEqual(settings, {"hosted": True, "provider": "openai", "model": "vision-a",
                                    "modelReady": True, "apiTokenRequired": False})
        for path in ("/api/settings", "/api/models"):
            result = await self.client.post(path, headers=self.web_headers, json={})
            self.assertEqual(result.status_code, 404)
        self.assertEqual(Upstream.calls, [])

    async def test_unrelated_web_origins_cannot_submit_an_image(self):
        for path in ("/api/analyze", "/v1/extract"):
            response = await self.client.post(path, headers={"Origin": "https://other.example.com"}, content=self.image)
            self.assertEqual(response.status_code, 403)
        self.assertEqual((await self.client.post("/api/analyze", content=self.image)).status_code, 403)
        self.assertEqual(Upstream.calls, [])

    async def test_browser_can_edit_and_export_without_model(self):
        headers = {**self.web_headers, "Content-Type": "image/png"}
        data = (await self.client.post("/api/analyze", headers=headers, content=self.image)).json()
        self.assertEqual(data["sha256"], hashlib.sha256(self.image).hexdigest())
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

    async def test_detail_regions_and_box(self):
        response = await self.client.post("/v1/palette?detail=true&box=1,2,101,52",
                                          headers=self.api_headers, content=self.image)
        data = response.json()
        self.assertEqual((data["width"], data["height"]), (100, 50))
        self.assertEqual(len(data["regions"]["vertical"]), 5)
        bad = await self.client.post("/v1/palette?box=0,1,500,1", headers=self.api_headers, content=self.image)
        self.assertEqual(bad.status_code, 400)

    async def test_exclusions(self):
        r = await self.client.post("/v1/palette", params={"exclude": "0,0,100,250;300,0,400,250"},
                                   headers=self.api_headers, content=self.image)
        self.assertEqual(r.status_code, 200)
        self.assertAlmostEqual(r.json()["visual"][0]["visible"], .5, places=2)
        self.assertIn("pairs", r.json()["styleEvidence"])
        r = await self.client.post("/v1/palette?exclude=0,1,2", headers=self.api_headers, content=self.image)
        self.assertEqual(r.status_code, 400)

    async def test_api_is_stateless(self):
        with patch("stylecard.extract.preview_image") as preview:
            result = await self.client.post("/v1/palette?count=3&language=en", headers=self.api_headers, content=self.image)
            preview.assert_not_called()
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertNotIn("id", data)
        self.assertNotIn("sha256", data)
        self.assertEqual(len(data["palette"]), 3)
        self.assertEqual(data["palette"][0]["role"], "main")
        self.assertTrue(all(label.isascii() for label in data["labels"].values()))
        self.assertTrue(data["prompt"].startswith("Color palette: main"))
        schema = (await self.client.get("/openapi.json", headers=self.api_headers)).json()
        self.assertEqual(set(schema["paths"]), {"/v1/palette", "/v1/extract", "/v1/capabilities", "/v1/batch", "/v1/joint"})
        self.assertEqual(Upstream.calls, [])

    async def test_english_output_normalizes_model_categories_and_roles(self):
        Upstream.replies.append(json.dumps({**GOOD, "name": "Woodcut", "prefix": "flat blocks of ink"}))
        response = await self.client.post("/v1/extract?language=en&count=4", headers=self.api_headers, content=self.image)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["card"]["category"], "2D illustration and animation")
        self.assertTrue(data["prompt"].startswith("flat blocks of ink\nColor palette: main"))
        self.assertEqual([p["role"] for p in data["palette"][:3]], ["main", "paper white", "accent"])

    async def test_browser_error_language_is_independent_of_model_output(self):
        async def submit(language):
            headers = {**self.web_headers, **self.api_headers, "Accept-Language": language}
            result = await self.client.post("/api/analyze", headers=headers, content=b"not an image")
            self.assertEqual(result.status_code, 400)
            return result.json()["error"]

        self.assertIn("Cannot read", await submit("en-US"))
        self.assertIn("无法读取", await submit("zh-CN"))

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
