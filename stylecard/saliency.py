"""Multi-scale center-surround contrast and geometric hints. No object labels."""
import numpy as np
from PIL import Image

from .color import rgb_to_oklab


def _box(a, radius):
    # Summed area table, cropped at image edges.
    h, w = a.shape[:2]
    table = np.zeros((h + 1, w + 1, a.shape[2]))
    table[1:, 1:] = a.cumsum(0).cumsum(1)
    y, x = np.ogrid[:h, :w]
    y0, y1 = np.maximum(0, y - radius), np.minimum(h, y + radius + 1)
    x0, x1 = np.maximum(0, x - radius), np.minimum(w, x + radius + 1)
    return table[y1, x1] + table[y0, x0] - table[y0, x1] - table[y1, x0]


def _long_lines(valid, magnitude, dx, dy):
    """Vote for long supported axes, rejecting clumps of isolated responses."""
    h, w = valid.shape
    if min(h, w) < 12 or not valid.any():
        return []
    y, x = np.nonzero(valid & (magnitude >= max(.06, np.quantile(magnitude[valid], .4))))
    span = max(w, h)
    if len(x) < .25 * span:
        return []
    gx, gy = dx[y,x], dy[y,x]
    votes = []
    for angle in range(0, 180, 2):
        a = np.deg2rad(angle)
        u, v = np.cos(a), np.sin(a)
        aligned = np.abs(gx*u + gy*v) <= .4 * magnitude[y, x]
        if aligned.sum() < span * .18:
            continue
        xs, ys = x[aligned], y[aligned]
        bins = np.rint((ys*u - xs*v) / 2).astype(int) + span
        counts = np.bincount(bins)
        idx = counts.argmax()
        if counts[idx] < span * .18:
            continue
        on = bins == idx
        along = np.unique(np.rint(xs[on]*u + ys[on]*v).astype(int))
        runs = np.split(along, np.flatnonzero(np.diff(along) > 5)+1)
        coverage = round(max(len(run) for run in runs) / span, 3)
        if coverage >= .30:
            votes.append((coverage, int(counts[idx]), angle))
    lines = []
    for coverage, _, angle in sorted(votes, reverse=True):
        if all(abs((angle - line["angle"] + 90) % 180 - 90) >= 15 for line in lines):
            lines.append({"angle": angle, "span": coverage})
        if len(lines) == 3:
            break
    return lines


def _geometry(light, mask):
    both = mask & mask[:, ::-1]
    mirror = None
    if both.sum() >= max(4, .5 * mask.sum()) and light[both].std() > .025:
        a = light[both]
        b = light[:, ::-1][both]
        mirror = round(float(np.mean((a-a.mean()) * (b-b.mean())) / a.var()), 3)
    # Tangent direction of local edges, clockwise in screen coordinates.
    dx = (light[:-1, 1:] + light[1:, 1:] - light[:-1, :-1] - light[1:, :-1]) / 2
    dy = (light[1:, :-1] + light[1:, 1:] - light[:-1, :-1] - light[:-1, 1:]) / 2
    magnitude = np.hypot(dx, dy)
    valid = mask[:-1, :-1] & mask[:-1, 1:] & mask[1:, :-1] & mask[1:, 1:] & (magnitude > .04)
    bins = ((np.arctan2(dy[valid], dx[valid]) / np.pi * 4 + 2.5) // 1).astype(int) % 4
    weights = np.bincount(bins, weights=magnitude[valid], minlength=4)
    return {"axes": _long_lines(valid, magnitude, dx, dy), "mirrorX": mirror, "edgeAngles": (weights / weights.sum()).round(3).tolist() if weights.sum() else None}


def measure_attention(image, candidates, *, rank=False):
    scale = min(1, 192 / max(image.size))
    w, h = (max(1, round(n * scale)) for n in image.size)
    px = np.asarray(image.resize((w, h), Image.Resampling.NEAREST))
    visible = px[..., 3] >= 128 if image.mode == "RGBA" else np.ones((h, w), bool)
    lab = rgb_to_oklab(px[..., :3])
    info = _geometry(lab[..., 0], visible)
    info["peaks"] = []
    if not visible.any():
        return info
    source = np.dstack((lab * visible[..., None], visible))

    def blurred(radius):
        sums = _box(source, radius)
        return sums[..., :3] / np.maximum(1, sums[..., 3:])

    fine, medium, broad = (blurred(r) for r in (1, 5, 20))
    def contrast(a, b):
        return np.linalg.norm((a-b) * [1, 1.8, 1.8], axis=2)

    local = contrast(lab, medium)
    response = (.25 * local + .45 * contrast(fine, broad) + .3 * contrast(medium, broad)) * visible
    high = (lab[..., 0] > .85) & (lab[..., 0] - broad[..., 0] > .12) & visible
    info["brightGlints"] = round(float(high.sum() / visible.sum()), 5)
    info["microContrast"] = round(float(contrast(lab, fine)[visible].mean()), 4)
    # Select spatially distinct centers. Flat images have no forced focal point.
    y, x = np.ogrid[:h, :w]
    scores = response.copy()
    for _ in range(5):
        i, j = np.unravel_index(scores.argmax(), scores.shape)
        if scores[i, j] < .05:
            break
        window = ((y-i)**2 + (x-j)**2 <= 5**2) & visible
        info["peaks"].append({"xy": [round(float((j+.5)/w), 4), round(float((i+.5)/h), 4)],
                              "score": round(float(scores[i, j]), 4),
                              "fineContrast": round(float(local[window].mean()), 4),
                              "highlight": bool(high[i, j])})
        scores[((y-i)/h)**2 + ((x-j)/w)**2 < .14**2] = 0
    if rank:
        focus = np.zeros_like(visible)
        for peak in info["peaks"][:3]:
            u, v = peak["xy"]
            focus |= ((x+.5)/w-u)**2 + ((y+.5)/h-v)**2 < .075**2
        # Use robust upper contrast within each color, not its single brightest pixel.
        best = np.full((h, w), .055**2)
        nearest = np.full((h, w), -1)
        for k, c in enumerate(candidates):
            diff = lab - c.lab
            d = np.einsum("ijk,ijk->ij", diff, diff)
            match = visible & (d < best)
            nearest[match], best[match] = k, d[match]
        for k, c in enumerate(candidates):
            values = response[nearest == k]
            if len(values) >= 3:
                c.focus = max(c.focus, round(float(focus[nearest == k].sum() / max(12, len(values))), 4))
                c.saliency = max(c.saliency, round(float(np.quantile(values, .75)), 4))
    return info
