import json
import unittest

from stylecard.color import analyze, select_palette
from stylecard.prompt import (
    build_repair_request,
    build_request,
    build_system_prompt,
    build_user_text,
    format_prompt,
    normalize_card,
    normalize_category,
    palette_line,
    parse_model_json,
    to_css_variables,
)

from .helpers import make_pixels

ANALYSIS = analyze(
    make_pixels([("#1F2A44", 6000), ("#E8DCC0", 3000), ("#4A6FA5", 900), ("#E8742A", 60), ("#C03A2B", 40)], noise=0)
)
CANDIDATES = ANALYSIS.candidates


def card(palette, **extra):
    return {"name": "测试风格", "category": "插画", "prefix": "平涂，冷蓝主色", "palette": palette, **extra}


class ParseTest(unittest.TestCase):
    def test_tolerates_fences_prose_think_blocks_and_wrappers(self):
        obj = {"name": "a", "prefix": "b"}
        text = json.dumps(obj)
        for reply in (
            text,
            f"```json\n{text}\n```",
            f"好的，结果如下：\n{text}\n希望有帮助",
            f"<think>先看看{{构图}}</think>{text}",
            f"[{text}]",
            json.dumps({"cards": [obj]}),
        ):
            self.assertEqual(parse_model_json(reply), obj, reply)
        for bad in ("抱歉，我无法处理这张图片", "[1, 2]"):
            with self.assertRaisesRegex(ValueError, "JSON"):
                parse_model_json(bad)

    def test_normalize_category(self):
        self.assertEqual(normalize_category("3D / CG"), "3D / CG")
        self.assertEqual(normalize_category("3d/cg"), "3D / CG")
        self.assertEqual(normalize_category("2D 绘制与动画"), "2D 绘制与动画")
        self.assertEqual(normalize_category("水彩插画"), "2D 绘制与动画")
        self.assertEqual(normalize_category("Street photography"), "真人摄影")
        self.assertEqual(normalize_category("三维渲染"), "3D / CG")
        self.assertEqual(normalize_category("拼贴"), "特殊与混合媒介")


class NormalizeCardTest(unittest.TestCase):
    def test_explicit_count_fills_missing_colors_without_duplicates(self):
        main = {"id": CANDIDATES[0].id, "role": "dominant"}
        reply = card([main, main, {"hex": "#00FF00", "role": "invented"}])
        for count in (1, 4, 8):
            with self.subTest(count=count):
                _, palette = normalize_card(reply, CANDIDATES, ANALYSIS.histogram, count, language="en")
                colors = {p["hex"] for p in palette}
                self.assertEqual(len(colors), min(count, len(CANDIDATES)))
                self.assertEqual(len(colors), len(palette))
                self.assertLessEqual(colors, {c.hex for c in CANDIDATES})
                self.assertEqual(palette[0]["role"], "dominant")
                self.assertTrue(all(p["role"] and p["role"].isascii() for p in palette))
        self.assertEqual(len(normalize_card(reply, CANDIDATES)[1]), 1)

    def test_palette_colors_resolve_to_real_image_colors(self):
        navy = CANDIDATES[0]
        light = next(c for c in CANDIDATES if c.L > 0.85)
        accent = next(c for c in CANDIDATES if c.C > 0.15)
        result_card, palette = normalize_card(
            card(
                [
                    {"id": navy.id, "role": "主色", "hex": navy.hex},
                    {"id": "C99", "role": "辅助色", "hex": "#E9DDC1"},
                    {"id": accent.id, "role": "点缀色", "hex": "#123456"},
                    {"role": "重复", "hex": navy.hex},
                    {"role": "编造", "hex": "#00FF00"},
                    {"role": "", "hex": navy.hex},
                    "oops",
                ]
            ),
            CANDIDATES,
            ANALYSIS.histogram,
        )
        self.assertEqual(result_card["category"], "2D 绘制与动画")
        self.assertEqual(
            [(p["role"], p["hex"]) for p in palette],
            [("主色", navy.hex), ("辅助色", light.hex), ("点缀色", accent.hex)],
        )
        self.assertTrue(all(p["share"] > 0 for p in palette))

    def test_colors_missing_from_candidates_are_checked_against_the_histogram(self):
        few = CANDIDATES[:2]
        _, palette = normalize_card(card([{"role": "点缀色", "hex": "#E8742A"}]), few, ANALYSIS.histogram)
        self.assertEqual(palette[0]["hex"], "#E8742A")
        self.assertAlmostEqual(palette[0]["share"], 60 / 10000, delta=0.001)
        with self.assertRaisesRegex(ValueError, "真实颜色"):
            normalize_card(card([{"role": "编造", "hex": "#00FF00"}]), few, ANALYSIS.histogram)

    def test_required_fields_aliases_and_limit(self):
        with self.assertRaisesRegex(ValueError, "风格前缀"):
            normalize_card({"name": "x", "palette": []}, CANDIDATES)
        many = [{"id": c.id, "role": f"色{i}", "hex": c.hex} for i, c in enumerate(CANDIDATES)]
        result_card, palette = normalize_card(
            card(many, prefix_en="flat color", suitable_for="海报", description="依据"), CANDIDATES, count=3
        )
        self.assertEqual(len(palette), 3)
        self.assertEqual(result_card["prefixEn"], "flat color")
        self.assertEqual(result_card["suitableFor"], "海报")
        self.assertEqual(result_card["descriptor"], "依据")


class PromptTest(unittest.TestCase):
    def test_system_prompt_adapts_to_language_and_count(self):
        auto = build_system_prompt()
        self.assertIn("3 到 7 个", auto)
        self.assertIn("简体中文", auto)
        self.assertNotIn("prefix_en", auto)
        self.assertIn("正好 5 个", build_system_prompt(count=5))
        bilingual = build_system_prompt("bilingual")
        example = json.loads(bilingual.rsplit("\n", 1)[1])
        self.assertTrue(example["prefix_en"] and example["palette"])
        self.assertIn("English", build_system_prompt("en"))

    def test_user_text_carries_measurements_candidates_and_description(self):
        suggested = select_palette(CANDIDATES)
        text = build_user_text(ANALYSIS.stats, CANDIDATES, suggested, "  雨夜街头  ")
        self.assertIn("【画面测量】", text)
        self.assertRegex(text, r"反差：\d\.\d\d（(低|中等|高)反差）")
        for c in CANDIDATES:
            self.assertIn(f"{c.id} {c.hex}", text)
        self.assertIn("【程序建议】主色 C1", text)
        self.assertTrue(text.endswith("【图片描述】\n雨夜街头"))
        self.assertNotIn("图片描述", build_user_text(ANALYSIS.stats, CANDIDATES))

    def test_request_puts_the_image_first_and_repair_appends_the_answer(self):
        request = build_request(("image/jpeg", "QUJD"), ANALYSIS.stats, CANDIDATES)
        content = request["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "image", "mime": "image/jpeg", "data": "QUJD"})
        self.assertEqual(content[1]["type"], "text")
        repair = build_repair_request(request, "not json", "模型没有返回可以解析的 JSON")
        self.assertEqual(repair["system"], request["system"])
        self.assertEqual([m["role"] for m in repair["messages"]], ["user", "assistant", "user"])
        self.assertIn("无法使用", repair["messages"][2]["content"][0]["text"])

    def test_output_formats(self):
        palette = [{"role": "主色", "hex": "#1F2A44"}, {"role": "点缀色", "hex": "#E8742A"}, {"role": "头巾蓝", "hex": "#232015"}]
        c = {"prefix": "平涂插画，冷蓝主色", "prefixEn": "flat illustration, cool blue"}
        self.assertEqual(format_prompt(c, palette), "平涂插画，冷蓝主色\n色卡：主色 #1F2A44、点缀色 #E8742A、头巾蓝 #232015")
        self.assertEqual(format_prompt(c, palette, "en"), "flat illustration, cool blue\nColor palette: main #1F2A44, accent #E8742A, #232015")
        self.assertEqual(palette_line([{"role": "辅助色 2", "hex": "#1F2A44"}, {"role": "主色·雾青灰", "hex": "#8A9690"}], "en"),
                         "Color palette: secondary 2 #1F2A44, main #8A9690")
        self.assertEqual(format_prompt({"prefix": "只有中文"}, [], "en"), "只有中文")
        self.assertIn("--color-2: #E8742A; /* 点缀色 */", to_css_variables(palette))


if __name__ == "__main__":
    unittest.main()
