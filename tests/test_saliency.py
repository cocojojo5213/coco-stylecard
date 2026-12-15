import json
import unittest

import numpy as np
from PIL import Image, ImageDraw

from stylecard.extract import joint_reference, load_reference
from stylecard.imaging import png_bytes
from stylecard.visual import measure_visual


def attention(image):
    result = measure_visual(image)["attention"]
    json.dumps(result, allow_nan=False)
    return result


class SaliencyTest(unittest.TestCase):
    def test_no_forced_focus_on_solid_transparent_or_tiny_images(self):
        for size in ((1, 1), (1, 90), (61, 43)):
            for color in ("white", (0, 0, 0, 0)):
                info = attention(Image.new("RGBA", size, color))
                self.assertEqual(info["peaks"], [])
                self.assertEqual(info["axes"], [])
                self.assertIsNone(info["mirrorX"])

    def test_hidden_rgb_does_not_create_an_edge(self):
        image = Image.new("RGBA", (128, 90), "black")
        image.paste((255, 255, 255, 0), (0, 0, 60, 90))
        info = attention(image)
        self.assertEqual(info["peaks"], [])
        self.assertEqual(info["axes"], [])

    def test_golden_lamp_and_specular_highlight(self):
        image = Image.new("RGB", (320, 240), "#152437")
        image.paste("#FFBF22", (155, 200, 165, 210))
        image.paste("#FFFAF0", (50, 190, 60, 200))
        ref = load_reference(png_bytes(image), detail=True)
        info = ref.visual[0]["attention"]
        self.assertGreater(info["brightGlints"], 0)
        self.assertTrue(all(p["xy"][1] > .70 for p in info["peaks"][:2]))
        self.assertTrue(any(p["highlight"] for p in info["peaks"]))
        self.assertEqual({p["hex"] for p in ref.summary()["palette"]}, {"#152437", "#FFBF22", "#FFFAF0"})
        self.assertEqual(info, attention(image))

    def test_mirror_and_line_orientation(self):
        image = Image.new("RGB", (128, 128), "black")
        image.paste("white", (48, 0, 80, 128))
        vertical = attention(image)
        self.assertEqual(vertical["mirrorX"], 1)
        self.assertEqual(vertical["axes"][0]["angle"], 90)
        self.assertEqual(attention(image.rotate(90))["axes"][0]["angle"], 0)
        image.paste("black", (0, 0, 128, 128))
        ImageDraw.Draw(image).line((0, 0, 127, 127), fill="white", width=4)
        self.assertAlmostEqual(attention(image)["axes"][0]["angle"], 45, delta=3)

    def test_noise_is_not_a_line(self):
        noise = Image.fromarray(np.random.default_rng(7).integers(0, 256, (192, 192), dtype=np.uint8))
        info = attention(noise)
        self.assertEqual(info["axes"], [])
        self.assertGreater(info["microContrast"], .05)

    def test_joint_uses_local_coordinates(self):
        images = []
        for x in (20, 75):
            image = Image.new("RGB", (100, 65), "black")
            image.paste("white", (x, 30, x+5, 35))
            images.append(png_bytes(image))
        profiles = joint_reference(images, detail=True).visual
        for i, x in enumerate((.225, .775)):
            self.assertAlmostEqual(profiles[i]["attention"]["peaks"][0]["xy"][0], x, delta=.04)
            self.assertEqual(profiles[i]["sheetBox"][0], i*768+334)
