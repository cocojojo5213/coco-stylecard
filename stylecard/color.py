"""Pixel-accurate palette extraction and objective image measurements in OKLab space."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .i18n import tr

MERGE_DE = 0.04
DISTINCT_STEPS = (0.08, 0.06, 0.045, 0.03, 0.0)
MAX_CANDIDATES = 14
ROLE_RANK = {"主色": 0, "辅助色": 1, "暗部": 2, "高光": 3, "点缀色": 4}

_M1 = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
_M2 = np.array(
    [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]
)
_M2_INV = np.array(
    [
        [1.0, 0.3963377774, 0.2158037573],
        [1.0, -0.1055613458, -0.0638541728],
        [1.0, -0.0894841775, -1.2914855480],
    ]
)
_M1_INV = np.array(
    [
        [4.0767416621, -3.3077115913, 0.2309699292],
        [-1.2684380046, 2.6097574011, -0.3413193965],
        [-0.0041960863, -0.7034186147, 1.7076147010],
    ]
)


def rgb_to_oklab(rgb) -> np.ndarray:
    """sRGB values in 0-255 (shape (..., 3)) to OKLab."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return np.cbrt(linear @ _M1.T) @ _M2.T


def oklab_to_rgb(lab) -> np.ndarray:
    """OKLab (shape (..., 3)) to sRGB integers in 0-255, clipped to the gamut."""
    linear = ((np.asarray(lab, dtype=np.float64) @ _M2_INV.T) ** 3) @ _M1_INV.T
    v = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.maximum(linear, 0) ** (1 / 2.4) - 0.055)
    return np.round(np.clip(v, 0.0, 1.0) * 255).astype(np.int64)


def rgb_to_hex(rgb) -> str:
    return "#" + "".join(f"{int(v):02X}" for v in rgb)


def normalize_hex(value) -> str:
    """'#abc' / 'a1b2c3' -> '#AABBCC' / '#A1B2C3'; anything else -> ''."""
    if not isinstance(value, str):
        return ""
    h = value.strip().lstrip("#")
    if len(h) == 3 and all(ch in "0123456789abcdefABCDEF" for ch in h):
        h = "".join(ch * 2 for ch in h)
    if len(h) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in h):
        return "#" + h.upper()
    return ""


def hex_to_rgb(value) -> tuple[int, int, int] | None:
    h = normalize_hex(value)
    return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)) if h else None


def hex_to_oklab(value) -> np.ndarray | None:
    rgb = hex_to_rgb(value)
    return rgb_to_oklab(rgb) if rgb else None


def delta_e(p, q) -> float:
    """Euclidean distance in OKLab; ~0.02 is a just-noticeable difference."""
    return float(np.linalg.norm(np.subtract(p, q)))


def _hue(a: float, b: float) -> float:
    return math.degrees(math.atan2(b, a)) % 360


def _hue_diff(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 360
    return 360 - d if d > 180 else d


# OKLab hue angles: red ~29°, orange ~55°, yellow ~110°, green ~142°, cyan ~195°, blue ~264°, magenta ~328°.
def _warm_mask(h: np.ndarray) -> np.ndarray:
    return (h >= 345) | (h < 105)


def _cool_mask(h: np.ndarray) -> np.ndarray:
    return (h >= 140) & (h < 300)


@dataclass
class Swatch:
    """A color that exists in the image, with the share of pixels it represents."""

    hex: str
    lab: tuple[float, float, float]
    share: float = 0.0
    id: str = ""
    saliency: float = 0.0
    focus: float = 0.0

    @classmethod
    def from_lab(cls, lab, share: float = 0.0, id: str = "") -> Swatch:
        rgb = oklab_to_rgb(lab)
        exact = rgb_to_oklab(rgb)  # describe the color that is actually displayed
        return cls(rgb_to_hex(rgb), tuple(float(v) for v in exact), float(share), id)

    @property
    def L(self) -> float:
        return self.lab[0]

    @property
    def C(self) -> float:
        return math.hypot(self.lab[1], self.lab[2])

    @property
    def h(self) -> float:
        return _hue(self.lab[1], self.lab[2])

    def to_dict(self) -> dict:
        return {
            **({"saliency": self.saliency, "focus": self.focus} if self.saliency else {}),
            "id": self.id,
            "hex": self.hex,
            "share": round(self.share, 5),
            "L": round(self.L, 4),
            "C": round(self.C, 4),
            "h": round(self.h, 1),
        }


@dataclass
class Histogram:
    """Per occupied 15-bit bin: a mean for clustering and a real sample for display."""

    lab: np.ndarray
    count: np.ndarray
    total: int
    sample_lab: np.ndarray

    def swatch(self, center: np.ndarray, members: np.ndarray, share: float) -> Swatch:
        samples = self.sample_lab[members]
        nearest = np.linalg.norm(samples - center, axis=1).argmin()
        return Swatch.from_lab(samples[nearest], share)


@dataclass
class Analysis:
    histogram: Histogram
    candidates: list[Swatch]
    stats: dict


def build_histogram(rgba, alpha_threshold: int = 128) -> Histogram:
    """RGBA (or RGB) uint8 pixels -> histogram with 5 bits per channel; transparent pixels are skipped."""
    px = np.asarray(rgba, dtype=np.uint8)
    px = px.reshape(-1, px.shape[-1])
    if px.shape[1] == 4:
        px = px[px[:, 3] >= alpha_threshold]
    rgb = px[:, :3].astype(np.int64)
    if not len(rgb):
        raise ValueError(tr("图片没有可分析的不透明像素", "The image has no visible pixels to analyze."))
    key = ((rgb[:, 0] >> 3) << 10) | ((rgb[:, 1] >> 3) << 5) | (rgb[:, 2] >> 3)
    count = np.bincount(key, minlength=32768)
    sums = np.stack([np.bincount(key, weights=rgb[:, i], minlength=32768) for i in range(3)], axis=1)
    used = count > 0
    mean = sums / np.maximum(count[:, None], 1)
    # Keep the observed pixel closest to each bin's mean, not the interpolated mean itself.
    error = ((rgb - mean[key]) ** 2).sum(axis=1)
    order = np.lexsort((error, key))
    starts = (np.cumsum(count) - count)[used]
    samples = rgb[order[starts]]
    return Histogram(rgb_to_oklab(mean[used]), count[used].astype(np.float64), len(rgb), rgb_to_oklab(samples))


def kmeans(points: np.ndarray, weights: np.ndarray, k: int, seed: int = 7, max_iter: int = 40):
    """Weighted k-means. Seeding is k-means++ with sqrt(count) weights so that small but
    distinct regions (accents) get their own cluster; updates use the true pixel counts."""
    n = len(points)
    k = min(k, n)
    rng = np.random.default_rng(seed)
    centers = [points[int(np.argmax(weights))]]
    nearest = np.full(n, np.inf)
    seed_weights = np.sqrt(weights)
    while len(centers) < k:
        nearest = np.minimum(nearest, ((points - centers[-1]) ** 2).sum(axis=1))
        p = seed_weights * nearest
        total = p.sum()
        if total <= 1e-12:
            break
        centers.append(points[rng.choice(n, p=p / total)])
    c = np.array(centers)

    def step(centers: np.ndarray):
        d = (points**2).sum(1)[:, None] - 2 * points @ centers.T + (centers**2).sum(1)[None, :]
        assign = d.argmin(axis=1)
        w = np.bincount(assign, weights=weights, minlength=len(centers))
        sums = np.stack(
            [np.bincount(assign, weights=weights * points[:, i], minlength=len(centers)) for i in range(3)],
            axis=1,
        )
        return w, sums

    for _ in range(max_iter):
        w, sums = step(c)
        updated = np.where(w[:, None] > 0, sums / np.maximum(w, 1e-12)[:, None], c)
        moved = float(np.sqrt(((updated - c) ** 2).sum(axis=1)).max())
        c = updated
        if moved < 1e-5:
            break
    w, sums = step(c)
    keep = w > 0
    return sums[keep] / w[keep, None], w[keep]


def merge_clusters(centers: np.ndarray, counts: np.ndarray, threshold: float = MERGE_DE):
    """Repeatedly merges the closest pair of clusters while they are perceptually near-identical."""
    labs = [np.array(c, dtype=np.float64) for c in centers]
    ws = [float(w) for w in counts]
    while len(labs) > 1:
        best, best_d = None, threshold
        for i in range(len(labs)):
            for j in range(i + 1, len(labs)):
                d = delta_e(labs[i], labs[j])
                if d < best_d:
                    best, best_d = (i, j), d
        if best is None:
            break
        i, j = best
        total = ws[i] + ws[j]
        labs[i] = (labs[i] * ws[i] + labs[j] * ws[j]) / total
        ws[i] = total
        del labs[j], ws[j]
    return labs, ws


def measure(hist: Histogram) -> dict:
    """Objective, pixel-based measurements used to ground the model's description."""
    L = hist.lab[:, 0]
    # Near black, OKLab turns 1/255 channel noise into visible-looking chroma; it is not perceivable.
    C = np.where(L < 0.12, 0.0, np.hypot(hist.lab[:, 1], hist.lab[:, 2]))
    h = np.degrees(np.arctan2(hist.lab[:, 2], hist.lab[:, 1])) % 360
    w = hist.count
    total = float(hist.total)
    chromatic = C >= 0.04
    tint = np.where(C >= 0.015, w * C, 0.0)  # weight hues by how strongly they are tinted
    tint_total = float(tint.sum())
    order = np.argsort(L)
    cumulative = np.cumsum(w[order])

    def percentile(p: float) -> float:
        return float(L[order][min(int(np.searchsorted(cumulative, p * total)), len(order) - 1)])

    shadows = float(w[L < 0.4].sum()) / total
    highlights = float(w[L > 0.75].sum()) / total
    p5, p50, p95 = percentile(0.05), percentile(0.5), percentile(0.95)
    return {
        "mean_l": float((L * w).sum()) / total,
        "p5": p5,
        "p50": p50,
        "p95": p95,
        "contrast": p95 - p5,
        "mean_c": float((C * w).sum()) / total,
        "vivid_share": float(w[C >= 0.1].sum()) / total,
        "neutral_share": float(w[C < 0.03].sum()) / total,
        "chromatic_share": float(w[chromatic].sum()) / total,
        "warm_share": float(tint[_warm_mask(h)].sum()) / tint_total if tint_total else 0.0,
        "cool_share": float(tint[_cool_mask(h)].sum()) / tint_total if tint_total else 0.0,
        "shadow_share": shadows,
        "mid_share": 1.0 - shadows - highlights,
        "highlight_share": highlights,
    }


_LABELS_EN = {
    "偏暗": "Dark", "适中": "Mid-key", "偏亮": "Bright",
    "低反差": "Low contrast", "中等反差": "Medium contrast", "高反差": "High contrast",
    "近黑白": "Monochrome", "低饱和": "Low saturation", "中等饱和": "Medium saturation", "高饱和": "High saturation",
    "近中性": "Neutral", "偏暖": "Warm", "偏冷": "Cool", "冷暖均衡": "Balanced",
}


def describe_stats(s: dict, language: str = "zh") -> dict:
    """Human-readable labels shared by measurements, exports and model prompts."""
    brightness = "偏暗" if s["mean_l"] < 0.4 else "偏亮" if s["mean_l"] > 0.72 else "适中"
    contrast = "低反差" if s["contrast"] < 0.3 else "高反差" if s["contrast"] > 0.55 else "中等反差"
    c = s["mean_c"]
    saturation = "近黑白" if c < 0.012 else "低饱和" if c < 0.045 else "中等饱和" if c < 0.09 else "高饱和"
    if c < 0.012:
        temperature = "近中性"
    elif s["warm_share"] >= 0.6 or (s["warm_share"] >= 0.45 and s["warm_share"] >= 2 * s["cool_share"]):
        temperature = "偏暖"
    elif s["cool_share"] >= 0.6 or (s["cool_share"] >= 0.45 and s["cool_share"] >= 2 * s["warm_share"]):
        temperature = "偏冷"
    else:
        temperature = "冷暖均衡"
    labels = {"brightness": brightness, "contrast": contrast, "saturation": saturation, "temperature": temperature}
    if language == "en":
        return {key: _LABELS_EN[value] for key, value in labels.items()}
    return labels


def measurement_line(stats: dict, language: str = "zh") -> str:
    labels = describe_stats(stats, language)
    return ("" if language == "en" else "明度") + " · ".join(labels.values())


def _vivid_core(lab: np.ndarray, count: np.ndarray, keep: float = 0.4) -> np.ndarray:
    """Mean of the most saturated `keep` share of a cluster's pixels. Small bright regions are
    perceived at their peak color, while their edges blend into the surroundings."""
    order = np.argsort(-np.hypot(lab[:, 1], lab[:, 2]))
    cumulative = np.cumsum(count[order])
    top = order[: int(np.searchsorted(cumulative, keep * cumulative[-1])) + 1]
    return (lab[top] * count[top, None]).sum(axis=0) / count[top].sum()


def _accent_score(c: Swatch, dominant_hue: float | None = None) -> float:
    contrast = _hue_diff(c.h, dominant_hue) / 180 if dominant_hue is not None and c.C >= 0.015 else 0.0
    return c.C * (0.5 + contrast) * c.share**0.25 * (1 + 6*c.saliency + 5*c.focus)


def analyze(rgba, k: int = 18, seed: int = 7, *, detail: bool = False) -> Analysis:
    """Histogram -> k-means -> merge -> candidate swatches (C1..Cn by area) + measurements."""
    hist = build_histogram(rgba)
    # In detail mode separate subtle hues that otherwise merge across a tonal ramp.
    scale = np.array([1., 2.5, 2.5]) if detail else 1.
    features = hist.lab * scale
    centers, counts = kmeans(features, hist.count, k, seed=seed)
    labs, _ = merge_clusters(centers, counts)
    assign = np.linalg.norm(features[:, None, :] - np.array(labs)[None], axis=2).argmin(axis=1)
    clusters = []
    for j, lab in enumerate(labs):
        lab = lab / scale
        members = assign == j
        share = float(hist.count[members].sum()) / hist.total
        if share < 0.002 and not (detail and share >= 0.0003 and (math.hypot(lab[1], lab[2]) >= 0.08 or lab[0] >= .85)):
            continue
        if share < 0.03 and math.hypot(lab[1], lab[2]) >= 0.03:
            lab = _vivid_core(hist.lab[members], hist.count[members])
        clusters.append(hist.swatch(lab, members, share))
    clusters.sort(key=lambda c: -c.share)
    if not detail and len(clusters) > MAX_CANDIDATES:
        head = clusters[: MAX_CANDIDATES - 2]
        dominant = _dominant_hue(clusters)
        tail = sorted(clusters[MAX_CANDIDATES - 2 :], key=lambda c: _accent_score(c, dominant), reverse=True)[:2]
        clusters = sorted(head + tail, key=lambda c: -c.share)
    for i, c in enumerate(clusters):
        c.id = f"C{i + 1}"
    return Analysis(hist, clusters, measure(hist))


def _pops(c: Swatch, picks: list[Swatch]) -> bool:
    return all(p.C < 0.04 or _hue_diff(c.h, p.h) >= 30 or c.C - p.C >= 0.07 for p in picks)


def _dominant_hue(candidates: list[Swatch]) -> float | None:
    tinted = [c for c in candidates if c.C >= 0.015]
    return max(tinted, key=lambda c: c.share * c.C).h if tinted else None


def _key_roles(by_share: list[Swatch], min_de: float) -> list[tuple[Swatch, str]]:
    """主色, 辅助色, 点缀色, 暗部, 高光 in priority order (each only if the image has one)."""
    picks: list[tuple[Swatch, str]] = []
    dominant = _dominant_hue(by_share)

    def chosen() -> list[Swatch]:
        return [s for s, _ in picks]

    def distinct(c: Swatch, threshold: float = min_de) -> bool:
        return all(c.id != s.id and delta_e(s.lab, c.lab) >= threshold for s in chosen())

    def best(items, score):
        items = list(items)
        return max(items, key=score) if items else None

    def accent_like(c: Swatch) -> bool:
        if c.share < 0.0003:
            return False
        if c.focus >= .30 and c.C >= .065 and c.saliency >= .055 and distinct(c, .035):
            return True
        if not _pops(c, chosen()):
            return False
        if c.C >= 0.07:
            return distinct(c)
        # Muted colors count when they contrast in hue with the image's dominant tint; such pairs
        # look clearly different even though they are close in OKLab.
        contrasting = dominant is not None and _hue_diff(c.h, dominant) >= 60
        return c.C >= 0.03 and contrasting and distinct(c, min(min_de, 0.05))

    main = by_share[0]
    picks.append((main, "主色"))
    secondary = next((c for c in by_share if distinct(c)), None)
    if secondary:
        picks.append((secondary, "辅助色"))
    accent = best((c for c in by_share if accent_like(c)), lambda c: _accent_score(c, dominant))
    if accent:
        picks.append((accent, "点缀色"))
    darkest = min(s.L for s in chosen())
    shadow = best(
        (c for c in by_share if c.share >= 0.015 and c.L < 0.45 and c.L < main.L - 0.15 and c.L < darkest and distinct(c)),
        lambda c: -c.L,
    )
    if shadow:
        picks.append((shadow, "暗部"))
    lightest = max(s.L for s in chosen())
    highlight = best(
        (c for c in by_share if (c.share >= 0.01 or (c.share >= .0003 and c.saliency >= .16))
         and c.L > 0.7 and c.L > main.L + 0.15 and c.L > lightest and distinct(c)),
        lambda c: c.L + (min(.12, c.saliency) + min(.08, c.share * 3) if c.saliency else 0),
    )
    if highlight:
        picks.append((highlight, "高光"))
    # A second focal hue may cover very little area (for example, an iris).
    focal = best((c for c in by_share if c.focus >= .35 and c.saliency >= .06 and c.C >= .065
                  and distinct(c, .035) and all(s.C < .04 or _hue_diff(c.h, s.h) >= 20 for s in chosen())),
                 lambda c: c.C * c.focus)
    if focal:
        picks.append((focal, "焦点色"))
    return picks


def _palette_error(candidates: list[Swatch], labs: list) -> float:
    """Area-weighted mean distance from the image's colors to their nearest palette color."""
    total = sum(c.share for c in candidates)
    return sum(c.share * min(delta_e(c.lab, lab) for lab in labs) for c in candidates) / total


def _extras(picks: list[Swatch], candidates: list[Swatch], min_de: float, limit: int, auto: bool) -> list[Swatch]:
    """Adds the colors that best cover the rest of the image. In auto mode it stops once the
    palette represents the image well (mean ΔE < 0.02) or a new color helps too little."""
    chosen = list(picks)
    labs = [s.lab for s in chosen]
    error = _palette_error(candidates, labs)
    added: list[Swatch] = []
    while len(chosen) < limit:
        pool = [c for c in candidates if all(c.id != s.id and delta_e(c.lab, s.lab) >= min_de for s in chosen)]
        if not pool:
            break
        gain, best = max(((error - _palette_error(candidates, labs + [c.lab]), c) for c in pool), key=lambda g: g[0])
        if auto and (error < 0.02 or gain < 0.005):
            break
        chosen.append(best)
        added.append(best)
        labs.append(best.lab)
        error -= gain
    return added


def _display_rank(role: str) -> int:
    return ROLE_RANK.get(role, 1 if role.startswith("辅助色") else 5)


def select_palette(candidates: list[Swatch], count="auto") -> list[dict]:
    """Chooses a palette with algorithmic roles, ordered for display.

    count: "auto" (as many colors as the image needs, at most 7) or a number (1-8).
    Key roles come first in priority order 主色 > 辅助色 > 点缀色 > 暗部 > 高光, so small
    palettes keep a characteristic accent; extra colors are added by how much of the image they cover.
    """
    if not candidates:
        return []
    by_share = sorted(candidates, key=lambda c: -c.share)
    target = None if count == "auto" else max(1, min(8, int(count)))
    limit = target or 7
    picks: list[tuple[Swatch, str]] = []
    for min_de in DISTINCT_STEPS:
        key = _key_roles(by_share, min_de)
        extras = _extras([s for s, _ in key], candidates, min_de, limit, auto=target is None)
        picks = key + [(s, f"辅助色 {i + 2}") for i, s in enumerate(extras)]
        if target is None or len(picks) >= target:
            break
    palette = [{"id": s.id, "hex": s.hex, "share": round(s.share, 5), "role": r} for s, r in picks[:limit]]
    palette.sort(key=lambda p: (_display_rank(p["role"]), -p["share"]))
    extra = 2
    for p in palette:
        if p["role"].startswith("辅助色 "):
            p["role"] = f"辅助色 {extra}"
            extra += 1
    return palette


def _target_lab(target) -> np.ndarray | None:
    return hex_to_oklab(target) if isinstance(target, str) else np.asarray(target, dtype=np.float64)


def locate_color(target, hist: Histogram, radius: float = 0.05, min_share: float = 0.002) -> Swatch | None:
    """Select a real sample near the weighted mean of bins around `target` (hex or OKLab)."""
    t = _target_lab(target)
    if t is None:
        return None
    near = np.linalg.norm(hist.lab - t, axis=1) <= radius
    w = float(hist.count[near].sum())
    if not w or w / hist.total < min_share:
        return None
    lab = (hist.lab[near] * hist.count[near, None]).sum(axis=0) / w
    return hist.swatch(lab, near, w / hist.total)


def coverage(target, hist: Histogram, radius: float = 0.05) -> float:
    """Share of the image whose color lies within `radius` of `target`."""
    t = _target_lab(target)
    if t is None or not hist.total:
        return 0.0
    near = np.linalg.norm(hist.lab - t, axis=1) <= radius
    return float(hist.count[near].sum()) / hist.total
