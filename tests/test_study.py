import json
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from stylecard.portrait import available
from stylecard.pose import estimate
from stylecard.study import (
    _accent,
    _face_light,
    _lighting,
    _perspective,
    _texture,
    _wardrobe,
    study,
)
from stylecard.visual import measure_visual, visual_prompt


class ClothingTest(unittest.TestCase):
    def test_top_bottom_and_solid(self):
        rgb = np.zeros((256, 256, 3), np.uint8)
        mask = np.ones((256, 256), bool)
        self.assertEqual(list(_wardrobe(rgb, mask, None)), ["overall"])
        rgb[:128] = (244, 245, 246)
        parts = _wardrobe(rgb, mask, None)
        self.assertEqual(parts["upper"]["hex"], "#F4F5F6")
        self.assertEqual(parts["lower"]["hex"], "#000000")
        self.assertEqual(len(parts["patches"]), 2)

    def test_open_layer(self):
        rgb = np.zeros((256, 256, 3), np.uint8)
        rgb[:, 86:170] = 255
        parts = _wardrobe(rgb, np.ones((256, 256), bool), None)
        self.assertEqual(parts["centerPanel"]["hex"], "#FFFFFF")
        self.assertEqual(parts["outerPanel"]["hex"], "#000000")

    def test_missing_pose_model(self):
        with patch("stylecard.pose._runtime", return_value=None):
            self.assertEqual(estimate(None, None, None), (None, None))


@unittest.skipUnless(available(), "requires OpenCV")
class StudyTest(unittest.TestCase):
    def setUp(self):
        self.rgb = np.full((256, 256, 3), 100, np.uint8)
        self.labels = np.zeros((256, 256), np.uint8)
        self.labels[20:80, 90:160] = 3
        self.labels[80:230, 70:180] = 4
        self.labels[120:240, 200:] = 4

    def test_isolation(self):
        self.rgb[:, 200:] = (255, 0, 0)
        mask = np.indices(self.labels.shape)[1] < 190
        with patch("stylecard.study.pose.estimate", return_value=({"score": 0.99}, mask)):
            data = study(Image.fromarray(self.rgb), self.labels, None)
        self.assertNotIn("clothes", data["accents"])
        self.assertIn("partialOverlap", data["warnings"])
        self.assertIn("faceMaskOnly", data["warnings"])
        self.assertEqual(data["primaryRegions"]["clothes"]["tones"], ["#646464"] * 3)
        json.dumps(data, allow_nan=False)

    def test_face_disagreement_and_fallback(self):
        face = {"box": [0.05, 0.05, 0.25, 0.25], "eyeLine": [None, None], "mouthXY": [0.15, 0.2]}
        self.rgb[48:54, 35:41] = (201, 10, 32)
        with patch("stylecard.study.pose.estimate", return_value=(None, None)):
            data = study(Image.fromarray(self.rgb), self.labels, face)
        self.assertIn("faceMaskConflict", data["warnings"])
        self.assertEqual(data["accents"]["mouth"]["hex"], "#C90A20")
        fallback = study(Image.fromarray(self.rgb), None, face)
        self.assertEqual(fallback["warnings"], ["noSegmentation"])
        self.assertIn("mouth", fallback["accents"])
        self.assertNotIn("light", fallback)

    def test_tint_and_rim(self):
        subject = self.labels > 0
        self.rgb[:] = (100, 140, 100)
        self.rgb[subject] = (160, 200, 160)
        light = _lighting(self.rgb, subject, ~subject)
        self.assertGreater(light["subjectMinusBackground"], 0.2)
        self.assertGreater(light["sharedTintRGB"][1], 0)
        self.rgb[subject] = (120, 80, 120)
        self.assertNotIn("sharedTintRGB", _lighting(self.rgb, subject, ~subject))
        self.rgb[subject] = 0
        self.rgb[80:230, 70:74] = 255
        self.rgb[80:230, 176:180] = 255
        self.assertGreater(_lighting(self.rgb, subject, ~subject)["rimMinusCore"], 0.8)

    def test_texture_and_boundary(self):
        gray = np.ones((256, 256), np.float32)
        valid = self.labels >= 0
        flat = _texture(gray, valid)
        self.assertEqual(flat["flatShare"], 1)
        self.assertIsNone(_perspective(gray, valid))
        gray[:, 128:] = 0
        self.assertAlmostEqual(_face_light(gray, valid)["boundaryDeg"], 90, delta=1)
        gray[:, 10:100:8] = 0
        lines = _texture(gray, valid)
        self.assertGreater(lines["inkShare"], 0.02)
        self.assertGreater(lines["sharpness"], flat["sharpness"])
        self.assertIsNone(lines["blurRetentionXY"][1])

    def test_noise_and_hidden_pixels(self):
        mask = self.labels > 0
        self.rgb[100, 100] = (255, 0, 0)
        self.assertIsNone(_accent(self.rgb, mask))
        self.assertIsNone(study(Image.new("RGBA", (90, 90)), None, None))
        self.assertIsNone(study(Image.new("RGB", (1, 500)), None, None))

    def test_detail_contract(self):
        image = Image.fromarray(self.rgb)
        self.assertNotIn("study", measure_visual(image))
        result = measure_visual(image, detail=True)
        self.assertIn("frame", result["study"])
        self.assertIn("inkShare", visual_prompt([result]))
