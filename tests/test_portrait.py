import json
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from stylecard.portrait import _measure, available, portrait
from stylecard.visual import measure_visual, visual_prompt


class PortraitTest(unittest.TestCase):
    def setUp(self):
        self.rgb = np.full((120, 100, 3), 200, np.uint8)
        self.rgb[:, :50] = (70, 40, 20)
        self.visible = np.ones((120, 100), bool)
        self.points = np.array([[10, 10], [80, 85], [30, 35], [70, 35],
                                [50, 50], [40, 70], [60, 70]], float)

    def test_samples_and_crop(self):
        face = _measure(self.rgb, self.visible, self.points, .9)
        left, right = face["cheeks"]
        self.assertEqual(left["hex"], "#462814")
        self.assertEqual(face["faceTones"][::2], ["#462814", "#C8C8C8"])
        self.assertLess(left["luma"], right["luma"])
        self.assertEqual(face["sideRegions"], [None, None])
        self.assertIsNone(face["belowFace"])
        self.assertEqual(face["box"], [.1, .0833, .9, .7917])
        json.dumps(face, allow_nan=False)

    def test_invisible_and_degenerate(self):
        self.visible[:, :45] = False
        face = _measure(self.rgb, self.visible, self.points, .9)
        self.assertIsNone(face["cheeks"][0])
        self.visible[:] = False
        self.assertIsNone(_measure(self.rgb, self.visible, self.points, .9))
        self.points[3] = self.points[2]
        self.assertIsNone(_measure(self.rgb, ~self.visible, self.points, .9))

    def test_detail_only(self):
        image = Image.fromarray(self.rgb)
        with patch("stylecard.portrait.available", return_value=True), patch(
                "stylecard.portrait._detect", return_value=[(self.points, .9)]) as detect:
            self.assertNotIn("portrait", measure_visual(image))
            detect.assert_not_called()
            profile = measure_visual(image, detail=True)
            self.assertIn("portrait", profile)
            self.assertIn("#462814", visual_prompt([profile]))
        with patch("stylecard.portrait.available", return_value=False):
            self.assertIsNone(portrait(image))

    @unittest.skipUnless(available(), "requires portrait extra")
    def test_detector_on_blank(self):
        self.assertIsNone(portrait(Image.new("RGB", (127, 251), "white")))
