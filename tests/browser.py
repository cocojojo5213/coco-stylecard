"""Optional browser regressions. Run with python -m tests.browser."""

import os
import threading
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from stylecard.server import create_server


DOCS = Path(__file__).resolve().parents[1] / "docs"


class WorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(executable_path=os.getenv("STYLECARD_TEST_BROWSER"))
        cls.addClassCleanup(cls.browser.close)
        server = create_server(0)
        cls.addClassCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.shutdown)
        cls.url = f"http://127.0.0.1:{server.server_port}/"

    def setUp(self):
        # Use an isolated browser context and never read the desktop model configuration.
        self.page = page = self.browser.new_page(locale="en-US")
        self.addCleanup(page.close)
        page.set_default_timeout(5000)
        self.errors = []
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.route("**/api/settings", lambda route: route.fulfill(
            json={"hosted": True, "model": "mock", "modelReady": True, "provider": "openai"}))
        page.goto(self.url)
        page.locator("#fileInput").set_input_files(DOCS / "sunset.png")
        expect(page.locator("#extractBtn")).to_be_enabled()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def restore(self):
        self.page.locator("#historyBtn").click()
        self.page.locator(".history-open").click()
        expect(self.page.locator("#resultBody")).to_be_visible()

    def test_library_versions_search_comparison_and_import(self):
        page = self.page
        page.locator("#themeBtn").click()
        page.locator("#saveHistoryBtn").click()
        page.locator("#cardFile").set_input_files(DOCS / "tidal-light.json")
        expect(page.locator("#f-name")).to_have_value("Tidal Light")
        page.locator("#copyVersion").click()
        page.locator("#historyBtn").click()
        expect(page.locator(".history-open")).to_have_count(2)
        page.get_by_role("button", name="Compare").first.click()
        page.get_by_role("button", name="Compare").last.click()
        expect(page.locator("#comparison article")).to_have_count(2)
        page.get_by_role("button", name="Favorite", exact=True).first.click()
        page.locator("#stars").click()
        expect(page.locator(".history-open")).to_have_count(1)
        page.locator("#searchCards").fill("missing")
        expect(page.locator(".history-open")).to_have_count(0)
        page.reload()
        expect(page.locator("html")).to_have_class("dark")

    def test_visual_grid(self):
        page = self.page
        page.locator("#visual summary").click()
        expect(page.locator(".visual-grid strong")).to_have_count(9)
        expect(page.locator(".visual-grid")).to_be_visible()
        expect(page.locator(".attention-map img")).to_be_visible()
        expect(page.locator(".attention-map span").first).to_have_text("1")
        page.locator("#uiLangBtn").click()
        expect(page.locator("#visual summary")).to_contain_text("构图与细节")

    def test_joint_workspace(self):
        page = self.page
        page.locator("#jointInput").set_input_files([DOCS / "sunset.png", DOCS / "tidal-light.png"])
        expect(page.locator("#imgMeta")).to_have_text("1536 × 768")
        expect(page.locator("#visual summary")).to_have_count(2)
        expect(page.locator(".attention-map canvas")).to_have_count(2)
        page.locator("#visual summary").first.click()
        expect(page.locator(".attention-map canvas").first).to_be_visible()
        page.route("**/api/extract", lambda r: r.fulfill(json={
            "card":{"name":"Joint", "lighting":"Soft", "prefix":"Ink"},
            "palette":[{"role":"main","hex":"#568486","share":0.2}], "model":"mock", "seconds":1}))
        with page.expect_request("**/api/extract") as req:
            page.locator("#extractBtn").click()
        self.assertEqual(req.value.post_data_json["joint"], 2)
        expect(page.locator("#f-lighting")).to_have_value("Soft")

    def test_mask_and_transfer_notes(self):
        page = self.page
        page.locator("#excludeBtn").click()
        r = page.locator("#preview").bounding_box()
        with page.expect_response("**/api/analyze?*") as res:
            page.mouse.move(r["x"]+12, r["y"]+12)
            page.mouse.down()
            page.mouse.move(r["x"]+112, r["y"]+100)
            page.mouse.up()
        self.assertLess(res.value.json()["visual"][0]["visible"], 1)
        expect(page.locator("#imgMeta")).to_have_text("1320 × 900")
        expect(page.locator("#evidence summary")).to_contain_text("Color relationships")
        page.locator("#manualCardBtn").click()
        page.locator("#cardBlock summary").click()
        for key, value in (("zones", "Source boat"), ("replace", "Remove boat"), ("artifacts", "Stamp"),
                           ("preserve", "Cool tones"), ("colorStrategy", "Sparse gold")):
            page.locator("#f-" + key).fill(value)
        page.locator("#promptMode").select_option("full")
        text = page.locator("#promptOut").inner_text()
        self.assertIn("Cool tones", text)
        self.assertIn("Sparse gold", text)
        self.assertNotIn("boat", text)
        self.assertNotIn("Stamp", text)

    def test_crop_and_return(self):
        page = self.page
        page.locator("#cropBtn").click()
        r = page.locator("#preview").bounding_box()
        page.mouse.move(r["x"]+20, r["y"]+20)
        page.mouse.down()
        page.mouse.move(r["x"]+120, r["y"]+100)
        page.mouse.up()
        expect(page.locator("#fullBtn")).to_be_visible()
        self.assertLess(page.locator("#preview").evaluate("img => img.naturalWidth"), 1320)
        page.locator("#fullBtn").click()
        expect(page.locator("#preview")).to_have_js_property("naturalWidth", 1320)

    def test_original_restore_reload_and_reattach(self):
        page = self.page
        page.locator("#manualCardBtn").click()
        page.locator("#f-name").fill("My palette")
        page.locator("#saveHistoryBtn").click()
        stats = page.locator("#stats").inner_text()
        page.locator("#fileInput").set_input_files(DOCS / "tidal-light.png")
        expect(page.locator("#cardBlock")).to_be_hidden()
        self.restore()
        expect(page.locator("#f-name")).to_have_value("My palette")
        expect(page.locator("#preview")).to_have_js_property("naturalWidth", 1320)
        expect(page.locator("#resetPaletteBtn")).to_be_enabled()
        page.reload()
        uploads = []
        page.on("request", lambda req: uploads.append(req.url) if "/api/analyze" in req.url else None)
        self.restore()
        expect(page.locator("#archiveNotice")).to_be_visible()
        expect(page.locator("#resetPaletteBtn")).to_be_disabled()
        expect(page.locator("#extractBtn")).to_be_disabled()
        self.assertEqual(page.locator("#stats").inner_text(), stats)
        self.assertEqual(uploads, [])
        page.locator("#f-name").fill("Edited")
        with page.expect_download() as download:
            page.locator("#downloadPngBtn").click()
        self.assertEqual(download.value.suggested_filename, "Edited.stylecard.png")
        expect(page.locator("#extractBtn")).to_be_disabled()
        page.locator("#originalInput").set_input_files(DOCS / "tidal-light.png")
        expect(page.locator("#status")).to_contain_text("does not match")
        expect(page.locator("#archiveNotice")).to_be_visible()
        page.locator("#originalInput").set_input_files(DOCS / "sunset.png")
        expect(page.locator("#archiveNotice")).to_be_hidden()
        expect(page.locator("#f-name")).to_have_value("Edited")
        expect(page.locator("#extractBtn")).to_be_enabled()
        expect(page.locator("#resetPaletteBtn")).to_be_enabled()

    def test_legacy_history_matches_candidates_and_upgrades_on_attach(self):
        page = self.page
        page.locator("#saveHistoryBtn").click()
        page.evaluate("""() => {
            const key = 'stylecard.history.v1';
            const [entry] = JSON.parse(localStorage.getItem(key));
            delete entry.sha256;
            delete entry.width;
            delete entry.height;
            localStorage.setItem(key, JSON.stringify([entry]));
        }""")
        page.reload()
        self.restore()
        expect(page.locator("#archiveNotice")).to_be_visible()
        page.locator("#originalInput").set_input_files(DOCS / "tidal-light.png")
        expect(page.locator("#status")).to_contain_text("does not match")
        page.locator("#originalInput").set_input_files(DOCS / "sunset.png")
        expect(page.locator("#extractBtn")).to_be_enabled()
        page.locator("#historyBtn").click()  # flush pending history edits
        fingerprint = page.evaluate("JSON.parse(localStorage.getItem('stylecard.history.v1'))[0].sha256")
        self.assertEqual(len(fingerprint), 64)

    def test_extraction_locks_edits_and_cancel_releases_them(self):
        page = self.page
        page.locator("#manualCardBtn").click()
        page.locator("#f-name").fill("Draft")
        routes = []
        page.route("**/api/extract", lambda route: routes.append(route))
        page.locator("#extractBtn").click()
        expect(page.locator("#resultBody")).to_have_js_property("inert", True)
        for control in ("countSelect", "langSelect", "description"):
            expect(page.locator("#" + control)).to_be_disabled()
        page.locator("#preview").click()
        expect(page.locator("#loupe")).to_be_hidden()
        page.locator("#cancelBtn").click()
        expect(page.locator("#resultBody")).to_have_js_property("inert", False)
        expect(page.locator("#f-name")).to_have_value("Draft")
        page.locator("#f-name").fill("After cancellation")
        routes[0].abort()
        expect(page.locator("#extractBtn")).to_be_enabled()


if __name__ == "__main__":
    unittest.main()
