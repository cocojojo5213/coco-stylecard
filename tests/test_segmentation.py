import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from stylecard.segmentation import _regions, segment, supports_face
from stylecard.visual import measure_visual


class SegmentTest(unittest.TestCase):
    def test_regions_without_face(self):
        labels = np.zeros((100, 100), int)
        rgb = np.zeros((100, 100, 3), np.uint8)
        labels[50:] = 4
        self.assertIsNone(_regions(rgb, labels))
        labels[:20] = 1
        labels[20:30] = 6
        rgb[:20] = (45, 27, 16)
        regions = _regions(rgb, labels)
        self.assertEqual(regions['hair']['tones'], ['#2D1B10'] * 3)
        self.assertEqual(regions['hair']['center'], [.5, .1])
        self.assertEqual(regions['background']['share'], .2)
        with patch('stylecard.visual.segment', return_value=(regions, labels)), patch(
                'stylecard.visual.portrait', return_value=None):
            image = Image.fromarray(rgb)
            self.assertNotIn('personRegions', measure_visual(image))
            self.assertEqual(measure_visual(image, detail=True)['personRegions'], regions)

    def test_veto_requires_other_face_evidence(self):
        labels = np.zeros((100, 100), int)
        box = [0, 0, .2, .2]
        self.assertTrue(supports_face(box, labels))
        labels[50:, 50:] = 3
        self.assertFalse(supports_face(box, labels))
        self.assertTrue(supports_face([.5, .5, 1, 1], labels))

    def test_missing_and_transparent(self):
        with patch('stylecard.segmentation._runtime', return_value=None):
            self.assertEqual(segment(Image.new('RGB', (100, 100))), (None, None))
        with patch('stylecard.segmentation.available', return_value=True):
            self.assertEqual(segment(Image.new('RGBA', (100, 100))), (None, None))
