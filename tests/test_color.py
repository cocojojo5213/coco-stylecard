import unittest

import numpy as np
from PIL import Image

from stylecard.color import (
    analyze,
    coverage,
    delta_e,
    describe_stats,
    hex_to_oklab,
    locate_color,
    normalize_hex,
    oklab_to_rgb,
    rgb_to_hex,
    rgb_to_oklab,
    select_palette,
)
from stylecard.extract import load_reference
from stylecard.imaging import png_bytes

from .helpers import BEIGE, BLUE, NAVY, ORANGE, make_pixels, scene


def near(hex_a: str, hex_b: str, tolerance: float = 0.02) -> bool:
    return delta_e(hex_to_oklab(hex_a), hex_to_oklab(hex_b)) < tolerance


def role_of(palette, hex_):
    return next((p["role"] for p in palette if near(p["hex"], hex_)), None)


class ColorScienceTest(unittest.TestCase):
    def test_oklab_reference_values_and_round_trip(self):
        L, a, b = rgb_to_oklab((255, 0, 0))
        self.assertAlmostEqual(L, 0.62796, places=4)
        self.assertAlmostEqual(a, 0.22486, places=4)
        self.assertAlmostEqual(b, 0.12585, places=4)
        white = rgb_to_oklab((255, 255, 255))
        self.assertAlmostEqual(white[0], 1.0, places=4)
        for hex_ in ("#000000", "#FFFFFF", NAVY, BEIGE, BLUE, ORANGE, "#7F7F7F", "#00FF00"):
            self.assertEqual(rgb_to_hex(oklab_to_rgb(hex_to_oklab(hex_))), hex_)

    def test_normalize_hex(self):
        self.assertEqual(normalize_hex("#abc"), "#AABBCC")
        self.assertEqual(normalize_hex(" a1b2c3 "), "#A1B2C3")
        self.assertEqual(normalize_hex("#12345"), "")
        self.assertEqual(normalize_hex("red"), "")
        self.assertEqual(normalize_hex(42), "")


class PaletteTest(unittest.TestCase):
    def test_fine_stripes_remain_black_and_white(self):
        pixels = np.zeros((720, 720), dtype=np.uint8)
        pixels[:, 1::2] = 255
        ref = load_reference(png_bytes(Image.fromarray(pixels)))
        palette = ref.summary()["palette"]
        self.assertEqual({p["hex"] for p in palette}, {"#000000", "#FFFFFF"})
        for p in palette:
            self.assertAlmostEqual(p["share"], 0.5, delta=0.01)

    def test_swatches_and_histogram_matches_are_observed_pixels(self):
        colors = {"#182A44", "#1E2A44"}
        analysis = analyze(make_pixels([("#182A44", 100), ("#1E2A44", 100)], noise=0))
        self.assertEqual(len(analysis.candidates), 1)
        self.assertIn(analysis.candidates[0].hex, colors)
        self.assertIn(locate_color("#1B2A44", analysis.histogram).hex, colors)

    def test_thin_line_on_transparency_survives_sampling(self):
        image = Image.new("RGBA", (1800, 100))
        image.paste((245, 0, 91, 255), (0, 48, 1800, 49))
        ref = load_reference(png_bytes(image))
        self.assertEqual([(s.hex, s.share) for s in ref.analysis.candidates], [("#F5005B", 1.0)])

    def test_transparent_rgb_key_is_ignored_and_composited_in_preview(self):
        image = Image.new("RGB", (100, 100), "#FF00FF")
        image.paste("#123456", (0, 0, 50, 100))
        image.info["transparency"] = (255, 0, 255)
        ref = load_reference(png_bytes(image))
        self.assertEqual([s.hex for s in ref.analysis.candidates], ["#123456"])
        self.assertEqual(ref.preview.getpixel((70, 70)), (255, 255, 255))

    def test_candidates_reproduce_real_colors_and_areas(self):
        candidates = analyze(scene()).candidates
        for hex_, share in ((NAVY, 0.6), (BEIGE, 0.3), (BLUE, 0.09), (ORANGE, 0.01)):
            c = next((c for c in candidates if near(c.hex, hex_)), None)
            self.assertIsNotNone(c, f"{hex_} missing from {[c.hex for c in candidates]}")
            self.assertAlmostEqual(c.share, share, delta=0.01)
        self.assertEqual([c.id for c in candidates], [f"C{i + 1}" for i in range(len(candidates))])

    def test_auto_palette_keeps_a_one_percent_accent(self):
        palette = select_palette(analyze(scene()).candidates)
        self.assertEqual(role_of(palette, NAVY), "主色")
        self.assertEqual(role_of(palette, BEIGE), "辅助色")
        self.assertEqual(role_of(palette, ORANGE), "点缀色")
        self.assertEqual(role_of(palette, BLUE), "辅助色 2")
        self.assertEqual(palette[0]["role"], "主色")
        self.assertEqual(palette[-1]["role"], "点缀色")

    def test_small_count_prefers_the_accent(self):
        palette = select_palette(analyze(scene()).candidates, 3)
        self.assertEqual([p["role"] for p in palette], ["主色", "辅助色", "点缀色"])

    def test_shadow_and_highlight_extend_the_tonal_range(self):
        pixels = make_pixels(
            [("#8A9A7B", 50000), ("#B5654A", 20000), ("#0E1210", 15000), ("#F7F3EA", 10000), ("#556B4F", 5000)]
        )
        palette = select_palette(analyze(pixels).candidates)
        self.assertEqual(role_of(palette, "#8A9A7B"), "主色")
        self.assertEqual(role_of(palette, "#0E1210"), "暗部")
        self.assertEqual(role_of(palette, "#F7F3EA"), "高光")

    def test_grayscale_yields_a_neutral_palette(self):
        regions = [(rgb_to_hex((v, v, v)), 2000) for v in range(0, 256, 15)]
        analysis = analyze(make_pixels(regions, noise=2))
        palette = select_palette(analysis.candidates)
        self.assertFalse(any(p["role"].startswith("点缀") for p in palette))
        self.assertTrue(all(c.C < 0.02 or c.L < 0.1 for c in analysis.candidates))
        label = describe_stats(analysis.stats)
        self.assertEqual(label["saturation"], "近黑白")
        self.assertEqual(label["temperature"], "近中性")

    def test_transparent_pixels_are_ignored(self):
        opaque = make_pixels([(NAVY, 3000)])
        clear = make_pixels([("#FF00FF", 3000)], alpha=0)
        analysis = analyze(np.vstack([opaque, clear]))
        self.assertEqual(analysis.histogram.total, 3000)
        self.assertTrue(all(near(c.hex, NAVY, 0.03) for c in analysis.candidates))
        with self.assertRaisesRegex(ValueError, "不透明像素"):
            analyze(clear)

    def test_analysis_is_deterministic(self):
        a, b = analyze(scene()), analyze(scene())
        self.assertEqual([c.to_dict() for c in a.candidates], [c.to_dict() for c in b.candidates])
        self.assertEqual(select_palette(a.candidates), select_palette(b.candidates))

    def test_locate_color_returns_real_colors_only(self):
        hist = analyze(scene()).histogram
        found = locate_color("#E07030", hist)
        self.assertIsNotNone(found)
        self.assertTrue(near(found.hex, ORANGE, 0.03))
        self.assertAlmostEqual(found.share, 0.01, delta=0.003)
        self.assertIsNone(locate_color("#00FF00", hist))
        self.assertAlmostEqual(coverage(NAVY, hist), 0.6, delta=0.01)


class MeasurementTest(unittest.TestCase):
    def test_warmth_coolness_contrast_brightness(self):
        warm = describe_stats(analyze(make_pixels([("#D98C3F", 6000), ("#8C3B1E", 4000)])).stats)
        self.assertEqual(warm["temperature"], "偏暖")
        cool = describe_stats(analyze(make_pixels([("#3F6FD9", 6000), ("#1E5A8C", 4000)])).stats)
        self.assertEqual(cool["temperature"], "偏冷")
        fog = describe_stats(analyze(make_pixels([("#B8BEC4", 6000), ("#C9CED2", 4000)])).stats)
        self.assertEqual(fog["contrast"], "低反差")
        self.assertEqual(fog["brightness"], "偏亮")
        hard = analyze(make_pixels([("#0A0A0A", 5000), ("#F5F5F5", 5000)])).stats
        self.assertEqual(describe_stats(hard)["contrast"], "高反差")
        self.assertAlmostEqual(hard["shadow_share"], 0.5, delta=0.01)
        self.assertAlmostEqual(hard["highlight_share"], 0.5, delta=0.01)


if __name__ == "__main__":
    unittest.main()
