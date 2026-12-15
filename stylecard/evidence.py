"""Separate measured color relationships from model interpretations."""

from .color import delta_e, select_palette
from .prompt import localized_palette


def portrait_direction(profiles):
    """Optional creative direction, never a classification of people in the input."""
    if not any(p.get("portrait") or p.get("personRegions") for p in profiles):
        return None
    return {
        "scope": "adultPortraitOnly",
        "zh": {
            "expression": "神态松弛、自持，注意力自然落在当下的动作上。保留原有视线方向，眼睑放松，嘴角自然。"
                          "让妩媚藏在目光的停顿和肩颈的姿态里，吸引力来自人物自己的状态。",
            "figure": "保留人物自身的骨架、体量与比例。肩颈舒展，重心有支撑，胸部随重力、姿势和衣料自然起伏，"
                      "大腿轮廓柔和连贯，屈膝和坐姿保留真实的受力和挤压。",
            "avoid": "讨好式笑容、刻意挑逗、强加噘嘴或媚眼、过度挺胸扭腰、球形高耸胸型、夸张聚拢、"
                     "刻意强化股四头肌分块、硬刻肌肉线条、过度瘦腿。"
        },
        "en": {
            "expression": "Relaxed and self-possessed, absorbed in the moment. Preserve the original gaze, "
                          "with relaxed eyelids and a natural mouth. Let quiet allure come through the timing "
                          "of a glance and the carriage of the neck and shoulders.",
            "figure": "Keep the subject's individual build, volume and proportions. Ground the weight naturally. "
                      "Let the bust follow gravity, posture and fabric support. Keep the thigh contours continuous "
                      "with natural compression when seated or bending the knee.",
            "avoid": "Approval-seeking smiles, staged seduction, forced pouting or bedroom eyes, exaggerated "
                     "arching, rigid spherical or pushed-up bust, sculpted quad separation, etched muscle "
                     "definition, excessive leg slimming."
        }
    }


def eligible(candidates, profiles):
    # A color used in the interior of another reference is still useful.
    flagged = {color for p in profiles for color in p.get("cornerMarks", [])}
    for profile in profiles:
        flagged -= set(profile.get("colorCells", {})) - set(profile.get("cornerMarks", []))
    return [c for c in candidates if c.hex not in flagged] or candidates


def region_hints(profile):
    """Spatial cues only. Object names require a vision model."""
    grid = profile.get("grid", [])
    cells = [(i + 1, cell) for i, cell in enumerate(grid) if cell["detail"] is not None]
    if not cells:
        return {}
    lo = min(c["detail"] for _, c in cells)
    hi = max(c["detail"] for _, c in cells)
    return {"quiet": [i for i, c in cells if c["detail"] <= .015],
            "detailPeaks": [i for i, c in cells if hi - lo >= .01 and c["detail"] >= hi * .85],
            "bright": [i for i, c in cells if c["luma"] >= .75],
            "dark": [i for i, c in cells if c["luma"] <= .25]}


def style_evidence(candidates, profiles, count="auto", language="zh"):
    clean = eligible(candidates, profiles)
    palette = select_palette(clean, count)
    by_hex = {c.hex: c for c in clean}
    base = by_hex[palette[0]["hex"]]
    pairs = []
    for item in palette[1:]:
        c = by_hex[item["hex"]]
        angle = abs((c.h - base.h + 180) % 360 - 180)
        if min(c.C, base.C) < .025:
            kind = "neutral"
        elif angle <= 40:
            kind = "analogous"
        elif angle >= 150:
            kind = "opposing"
        else:
            kind = "distinct"
        pairs.append({"hex": c.hex, "relation": kind,
                      "hueGap": None if kind == "neutral" else round(angle, 1),
                      "lightnessDelta": round(c.L - base.L, 4),
                      "chromaDelta": round(c.C - base.C, 4),
                      "distance": round(delta_e(c.lab, base.lab), 4),
                      "areaRatio": round(c.share / base.share, 5)})
    direction = portrait_direction(profiles)
    return {**({"portraitDirection": direction} if direction else {}),
            "regionHints": [region_hints(p) for p in profiles],
            "base": base.hex, "pairs": pairs, "palette": localized_palette(palette, language),
            "suspectedMarks": [c.hex for c in candidates if c.hex not in by_hex]}
