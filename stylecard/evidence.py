"""Separate measured color relationships from model interpretations."""

from .color import delta_e, select_palette
from .prompt import localized_palette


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
    return {"regionHints": [region_hints(p) for p in profiles],
            "base": base.hex, "pairs": pairs, "palette": localized_palette(palette, language),
            "suspectedMarks": [c.hex for c in candidates if c.hex not in by_hex]}
