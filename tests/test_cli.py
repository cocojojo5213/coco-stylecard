import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from stylecard.cli import main

from .helpers import scene


def run(*argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("STYLECARD_")}
        os.environ["STYLECARD_CONFIG"] = str(self.dir / "config.json")
        for name in ("a.png", "b.png"):
            Image.fromarray(scene().reshape(250, 400, 4), "RGBA").save(self.dir / name)
        (self.dir / "notes.txt").write_text("not an image")

    def tearDown(self):
        os.environ.pop("STYLECARD_CONFIG", None)
        os.environ.update(self.env)
        self.tmp.cleanup()

    def test_palette_json_for_one_file(self):
        code, out, _ = run("palette", str(self.dir / "a.png"), "-n", "3", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([p["role"] for p in data["palette"]], ["主色", "辅助色", "点缀色"])
        self.assertEqual(data["width"], 400)

    def test_palette_folder_writes_cards(self):
        out_dir = self.dir / "cards"
        code, out, _ = run("palette", str(self.dir), "--card", str(out_dir))
        self.assertEqual(code, 0)
        self.assertIn("a.png", out)
        self.assertIn("色卡：主色", out)
        self.assertEqual(sorted(p.name for p in out_dir.iterdir()), ["a.palette.png", "b.palette.png"])

    def test_config_and_extract_without_model(self):
        code, out, _ = run("config", "--provider", "gemini", "--api-key", "abcdefghijklmnop")
        self.assertEqual(code, 0)
        self.assertIn("abc…mnop", out)
        self.assertNotIn("abcdefghijklmnop", out)
        code, _, err = run("extract", str(self.dir / "a.png"))
        self.assertEqual(code, 2)
        self.assertIn("还没有配置模型", err)

    def test_missing_path(self):
        code, _, err = run("palette", str(self.dir / "missing.jpg"))
        self.assertEqual(code, 2)
        self.assertIn("missing.jpg", err)


if __name__ == "__main__":
    unittest.main()
