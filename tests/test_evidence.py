import json
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image

from stylecard.extract import card_document, extract_style, load_reference
from stylecard.imaging import png_bytes

SHEET = Path(__file__).resolve().parents[1] / "docs" / "palettes.png"


class EvidenceTest(unittest.TestCase):
    def test_stamps_and_sun(self):
        for detail in (True, False):
            rain = load_reference(SHEET, box=(131, 867, 270, 1080), detail=detail).summary()
            evidence = rain["styleEvidence"]
            marks = set(evidence["suspectedMarks"])
            self.assertTrue(marks.intersection(p["hex"] for p in rain["palette"]))
            self.assertTrue(marks.isdisjoint(p["hex"] for p in evidence["palette"]))
            sun = load_reference(SHEET, box=(54, 322, 341, 544), detail=detail).summary()
            self.assertFalse(sun["styleEvidence"]["suspectedMarks"])
            self.assertTrue(any(p["share"] < .003 and p["role"] == "点缀色" for p in sun["styleEvidence"]["palette"]))

    def test_mask_before_crop_and_neutral(self):
        image = Image.new("RGB", (100, 80), "#555555")
        image.paste("white", (50, 0, 100, 80))
        image.paste("red", (60, 0, 80, 80))
        data = png_bytes(image)
        ref = load_reference(data, box=(20, 0, 90, 80), exclude=[(60, 0, 80, 80)])
        evidence = ref.summary()["styleEvidence"]
        self.assertEqual(ref.width, 70)
        self.assertEqual(len(evidence["pairs"]), 1)
        pair = evidence["pairs"][0]
        self.assertIsNone(pair["hueGap"])
        self.assertAlmostEqual(pair["areaRatio"], 2/3, places=4)
        self.assertGreater(pair["lightnessDelta"], 0)
        self.assertIn(3, evidence["regionHints"][0]["bright"])
        for rect in [(0, 0, 100, 80), (0, 0, 200, 80), (1, 2)]:
            with self.assertRaises(ValueError):
                load_reference(data, exclude=[rect])

    def test_model_fields_and_fixed_count_do_not_restore_overlay(self):
        image = Image.new("RGB", (120, 100), "#123456")
        image.paste("white", (0, 0, 30, 100))
        image.paste("red", (55, 20, 65, 30))
        ref = load_reference(png_bytes(image))
        fields = dict(zones="上方背景", artifacts="标识", colorStrategy="深蓝与白", preserve="冷调", replace="文字")
        answer = dict(name="test", prefix="flat", artifactIds=["C3"], **fields,
                      palette=[{"id": "C3", "role": "mark"}, {"id": "C1", "role": "main"}])
        with patch("stylecard.extract.providers.chat", return_value=json.dumps(answer)) as chat:
            out = extract_style(ref, {"model": "mock"}, count=3)
        self.assertIn("artifactIds", chat.call_args.args[1]["system"])
        self.assertEqual(out["styleEvidence"]["modelExcluded"], ["#FF0000"])
        self.assertEqual({p["hex"] for p in out["palette"]}, {"#123456", "#FFFFFF"})
        doc = card_document(out["card"], out["palette"])
        self.assertEqual({k: doc[k] for k in fields}, fields)

    def test_optional_portrait_direction(self):
        from stylecard.evidence import portrait_direction
        from stylecard.prompt import build_system_prompt, format_prompt

        self.assertIsNone(portrait_direction([{"study": {"frame": {}}}]))
        for signal in ("personRegions", "portrait"):
            direction = portrait_direction([{signal: {"sample": True}}])
            self.assertEqual(direction["scope"], "adultPortraitOnly")
            self.assertIn("重力", direction["zh"]["figure"])
            self.assertIn("self-possessed", direction["en"]["expression"])
            self.assertIn("quad", direction["en"]["avoid"])
            self.assertNotIn(direction["zh"]["avoid"], format_prompt({}, []))
        self.assertIn("省略不可见细节", build_system_prompt("en"))
