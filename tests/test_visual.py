import json
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageOps

from stylecard.extract import extract_style, joint_reference, load_reference
from stylecard.imaging import png_bytes
from stylecard.visual import measure_visual


class VisualTest(unittest.TestCase):
    def test_solid_and_tiny(self):
        flat = measure_visual(Image.new("RGB", (120, 90), "orange"))
        self.assertEqual(flat["quietFraction"], 1)
        self.assertEqual(flat["texture"], [0, 0, 0])
        for key in ("activityCenter", "darkCenter", "brightCenter", "chromaCenter"):
            self.assertIsNone(flat[key])
        tiny = measure_visual(Image.new("L", (1, 1)))
        self.assertEqual(tiny["texture"], [None] * 3)
        self.assertIsNone(tiny["quietFraction"])
        self.assertEqual(len(tiny["grid"]), 9)
        json.dumps(tiny, allow_nan=False)

    def test_mirror_and_highlight(self):
        image = Image.new("RGB", (180, 120), "#606060")
        image.paste("#FFEE00", (120, 0, 180, 40))
        image.paste("black", (0, 80, 60, 120))
        a = measure_visual(image)
        b = measure_visual(ImageOps.mirror(image))
        self.assertGreater(a["grid"][2]["luma"], a["grid"][6]["luma"])
        for key in ("brightCenter", "darkCenter", "activityCenter", "chromaCenter"):
            self.assertAlmostEqual(a[key][0] + b[key][0], 1)
            self.assertEqual(a[key][1], b[key][1])
        self.assertGreater(a["chromaCenter"][0], .8)
        self.assertLess(a["darkCenter"][0], .2)

    def test_transparent_padding_is_not_a_line(self):
        image = Image.new("RGBA", (200, 100), (255, 0, 0, 0))
        image.paste("white", (0, 0, 80, 100))
        profile = measure_visual(image)
        self.assertEqual(profile["visible"], .4)
        self.assertIsNone(profile["grid"][2]["luma"])
        self.assertEqual(profile["edges"]["edgeDensity"], 0)
        self.assertIsNone(profile["activityCenter"])

    def test_accent_location_is_not_global_area(self):
        image = Image.new("RGB", (900, 600), "#223344")
        image.paste("#FF7700", (720, 0, 810, 60))
        ref = load_reference(png_bytes(image))
        location = ref.visual[0]["colorCells"]["#FF7700"]
        self.assertEqual(location[2], 1)
        self.assertEqual(sum(location), 1)
        self.assertAlmostEqual(ref.analysis.candidates[-1].share, .01, delta=.001)

    def test_gradient_and_stripes(self):
        gradient = np.tile(np.arange(256, dtype=np.uint8), (64, 1))
        smooth = measure_visual(Image.fromarray(gradient))
        self.assertLess(smooth["texture"][0], smooth["texture"][2])
        stripes = (gradient % 2) * 255
        vertical = measure_visual(Image.fromarray(stripes))
        horizontal = measure_visual(Image.fromarray(stripes.T))
        self.assertEqual(vertical["edges"]["horizontalFraction"], 0)
        self.assertEqual(horizontal["edges"]["horizontalFraction"], 1)
        self.assertEqual(vertical["edges"]["strongFraction"], 1)
        self.assertGreater(vertical["texture"][0], smooth["texture"][0])

    def test_crop_is_measured_after_selection(self):
        image = Image.new("RGB", (600, 300), "black")
        image.paste("white", (300, 0, 600, 300))
        ref = load_reference(png_bytes(image), box=(300, 0, 600, 300), with_preview=False)
        self.assertEqual(ref.summary()["visual"][0]["grid"][0]["luma"], 1)
        self.assertIsNone(ref.preview)

    def test_joint_profiles_in_request_order(self):
        files = [png_bytes(Image.new("RGB", (90, 36), name)) for name in ("black", "white", "gray")]
        ref = joint_reference(files)
        self.assertEqual([p["grid"][0]["luma"] for p in ref.visual], [0, 1, .50196])
        reply = {"name": "test", "prefix": "plain", "palette": [{"id": "C1", "role": "main"}]}
        with patch("stylecard.extract.providers.chat", return_value=json.dumps(reply)) as chat:
            result = extract_style(ref, {"model": "mock"}, joint=3)
            parts = chat.call_args.args[1]["messages"][0]["content"]
            self.assertEqual(len(parts), 4)
            self.assertEqual(json.loads(parts[-1]["text"].split("【配色关系】")[0].strip().splitlines()[-1]), result["visual"])
