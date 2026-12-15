import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_repeat_batch_ignores_exports_but_explicit_inputs_still_work(self):
        folder = self.dir / "refs"
        folder.mkdir()
        Image.new("RGB", (10, 10), "red").save(folder / "demo.png")
        for _ in range(2):
            code, out, err = run("palette", str(folder), "--card", "--json")
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["file"], str(folder / "demo.png"))
        self.assertFalse((folder / "demo.palette.palette.png").exists())
        nested = folder / "out"
        nested.mkdir()
        (nested / "demo.STYLECARD.PNG").write_bytes(b"ignored")
        code, out, err = run("palette", str(folder), "-r", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["file"], str(folder / "demo.png"))
        code, out, err = run("palette", str(folder / "demo.palette.png"), "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["width"], 1600)

    def test_summary_only_does_not_build_preview(self):
        with patch("stylecard.extract.preview_image") as preview:
            for flags in ([], ["--json"]):
                code, _, err = run("palette", str(self.dir / "a.png"), *flags)
                self.assertEqual(code, 0, err)
            preview.assert_not_called()

    def test_english_palette_uses_the_same_measured_colors(self):
        options = ("palette", str(self.dir / "a.png"), "-n", "3", "--json")
        code, out, err = run(*options, "--lang", "en")
        self.assertEqual(code, 0, err)
        en = json.loads(out)
        zh = json.loads(run(*options)[1])
        self.assertEqual([p["role"] for p in en["palette"]], ["main", "secondary", "accent"])
        self.assertEqual([p["hex"] for p in en["palette"]], [p["hex"] for p in zh["palette"]])
        self.assertEqual(en["stats"], zh["stats"])
        self.assertTrue(all(label.isascii() for label in en["labels"].values()))
        self.assertEqual(zh["palette"][0]["role"], "主色")

    def test_palette_batch_continues_after_damaged_image(self):
        (self.dir / "0.png").write_bytes(b"broken")
        code, out, err = run("palette", str(self.dir), "--json")
        self.assertEqual(code, 1)
        self.assertIn("0.png", err)
        self.assertEqual([Path(item["file"]).name for item in json.loads(out)], ["a.png", "b.png"])

    def test_card_without_dir_keeps_both_inputs_with_same_stem(self):
        Image.new("RGB", (20, 20), "green").save(self.dir / "a.jpg")
        code, _, err = run("palette", str(self.dir / "a.jpg"), str(self.dir / "a.png"), "--card")
        self.assertEqual(code, 0, err)
        outputs = sorted(self.dir.glob("*.palette.png"))
        self.assertEqual(len(outputs), 2)
        self.assertNotEqual(outputs[0].read_bytes(), outputs[1].read_bytes())

    def test_invalid_config_is_a_usage_error(self):
        for flag, value in (("--base-url", "example.invalid"), ("--temperature", "5")):
            with self.subTest(flag=flag):
                code, _, err = run("config", flag, value)
                self.assertEqual(code, 2)
                self.assertTrue(err.strip())
                self.assertFalse((self.dir / "config.json").exists())

    def test_config_and_extract_without_model(self):
        code, out, _ = run("config", "--provider", "gemini", "--api-key", "abcdefghijklmnop")
        self.assertEqual(code, 0)
        self.assertIn("abc…mnop", out)
        self.assertNotIn("abcdefghijklmnop", out)
        code, _, err = run("extract", str(self.dir / "a.png"))
        self.assertEqual(code, 2)
        self.assertIn("还没有配置模型", err)

    def test_detail_and_crop(self):
        image = Image.new("RGB", (1000, 1000), "#203655")
        image.paste("#FF6A2A", (0, 0, 10, 100))
        path = str(self.dir / "accent.png")
        image.save(path)
        def colors(*flags):
            code, out, err = run("palette", path, "--json", *flags)
            self.assertEqual(code, 0, err)
            return [c["hex"] for c in json.loads(out)["palette"]]
        self.assertEqual(colors(), ["#203655"])
        self.assertIn("#FF6A2A", colors("--detail"))
        self.assertEqual(colors("--box", "0", "0", "10", "100"), ["#FF6A2A"])
        self.assertEqual(run("palette", path, "--box", "1", "0", "1001", "2")[0], 1)

    def test_joint_uses_each_image_and_exports_structure(self):
        reply = {"name": "雾", "prefix": "柔光", "lighting": "漫射光", "differences": "第二张更暖",
                 "palette": [{"role": "主色", "id": "C1"}]}
        with patch("stylecard.cli.load_config", return_value={"model":"test"}), \
                patch("stylecard.extract.providers.chat", return_value=json.dumps(reply)) as chat:
            code, out, err = run("extract", str(self.dir), "--joint", "--json")
            self.assertEqual(code, 0, err)
            request = chat.call_args.args[1]
            self.assertEqual([p["type"] for p in request["messages"][0]["content"]], ["image", "image", "text"])
            self.assertEqual(json.loads(out)["lighting"], "漫射光")
            self.assertEqual(len(json.loads(out)["files"]), 2)
            self.assertEqual(run("extract", str(self.dir / "a.png"), "--joint")[0], 2)

    def test_missing_path(self):
        code, _, err = run("palette", str(self.dir / "missing.jpg"))
        self.assertEqual(code, 2)
        self.assertIn("missing.jpg", err)


if __name__ == "__main__":
    unittest.main()
