"""Spatial measurements from visible pixels, independent of model output."""

import json

import numpy as np
from PIL import Image

from .color import rgb_to_oklab
from .portrait import portrait
from .saliency import measure_attention
from .segmentation import segment
from .study import study


def _round(value):
    return round(float(value), 5)


def _center(weights):
    mass = weights.sum()
    if mass <= 1e-6:
        return None
    h, w = weights.shape
    return [_round((weights.sum(axis=0) @ (np.arange(w) + .5)) / (mass * w)),
            _round((weights.sum(axis=1) @ (np.arange(h) + .5)) / (mass * h))]


def _differences(light, mask, step):
    """Attribute each valid pair's contrast to both endpoints, without wrapping."""
    total = np.zeros_like(light)
    count = np.zeros_like(light)
    horizontal = vertical = 0
    hard = 0
    for axis in (0, 1):
        a, b = [slice(None)] * 2, [slice(None)] * 2
        a[axis], b[axis] = slice(None, -step), slice(step, None)
        a, b = tuple(a), tuple(b)
        valid = mask[a] & mask[b]
        diff = np.abs(light[a] - light[b]) * valid
        edges = np.count_nonzero(diff >= .08)
        if axis == 0:
            horizontal = edges
        else:
            vertical = edges
        hard += np.count_nonzero(diff >= .22)
        for side in (a, b):
            total[side] += diff
            count[side] += valid
    pairs = count.sum() / 2
    edges = horizontal + vertical
    return (np.divide(total, count, out=np.zeros_like(total), where=count > 0),
            count > 0, {"contrast": _round(total.sum() / (2 * pairs)) if pairs else None,
                        "edgeDensity": _round(edges / pairs) if pairs else None,
                        "strongFraction": _round(hard / edges) if edges else None,
                        "horizontalFraction": _round(horizontal / edges) if edges else None})


def _locations(image, candidates):
    """Locate candidate colors using unblended samples, separate from cluster area."""
    scale = min(1, 192 / max(image.size))
    w, h = (max(1, round(n * scale)) for n in image.size)
    px = np.asarray(image.resize((w, h), Image.Resampling.NEAREST))
    mask = px[..., 3] >= 128 if image.mode == "RGBA" else np.ones((h, w), bool)
    y, x = np.nonzero(mask)
    if not len(x):
        return {}, []
    lab = rgb_to_oklab(px[mask, :3]).astype(np.float32)
    best = np.full(len(x), .05 ** 2, dtype=np.float32)
    chosen = np.full(len(x), -1, dtype=int)
    for i, c in enumerate(candidates):
        d = lab - np.asarray(c.lab, dtype=np.float32)
        distance = np.einsum("ij,ij->i", d, d)
        closer = distance < best
        best[closer] = distance[closer]
        chosen[closer] = i
    cells = ((y + .5) * 3 / h).astype(int) * 3 + ((x + .5) * 3 / w).astype(int)
    locations, marks = {}, []
    # Require two separated corner patches. A single small sun or lamp is not enough.
    sx, sy = (x + .5) / w, (y + .5) / h
    corner = ((sx < .18) | (sx > .82)) & ((sy < .24) | (sy > .76))
    for i, c in enumerate(candidates):
        hits = cells[chosen == i]
        if len(hits):
            distribution = np.bincount(hits, minlength=9) / len(hits)
            locations[c.hex] = [_round(v) for v in distribution]
            if c.share <= .035 and c.C >= .08 and len(hits) >= 10:
                counts = np.bincount(cells[(chosen == i) & corner], minlength=9)
                if counts.sum() >= .9 * len(hits) and (counts >= max(3, .08 * len(hits))).sum() >= 2:
                    marks.append(c.hex)
    return locations, marks


def measure_visual(image: Image.Image, candidates=(), *, detail=False) -> dict:
    # Resize before converting to arrays. Pillow resamples RGBA with premultiplied alpha.
    mode = "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
    if image.mode != mode:
        image = image.convert(mode)
    scale = min(1, 384 / max(image.size))
    size = tuple(max(1, round(n * scale)) for n in image.size)
    px = np.asarray(image.resize(size, Image.Resampling.BOX))
    mask = px[..., 3] >= 128 if mode == "RGBA" else np.ones(px.shape[:2], bool)
    result = {"schema": 1, "size": list(size), "visible": _round(mask.mean())}
    result["attention"] = measure_attention(image, candidates, rank=detail)
    if detail:
        regions, labels = segment(image)
        if regions:
            result["personRegions"] = regions
        if face := portrait(image, labels):
            result["portrait"] = face
        if signals := study(image, labels, face):
            result["study"] = signals
    if candidates:
        result["colorCells"], result["cornerMarks"] = _locations(image, candidates)
    if not mask.any():
        return result
    light = (px[..., :3] @ np.array([.2126, .7152, .0722], dtype=np.float32)) / 255
    fine, valid, edges = _differences(light, mask, 1)
    medium, _, mid = _differences(light, mask, 4)
    broad, _, large = _differences(light, mask, 16)
    activity = fine + medium + broad
    baseline = np.median(light[mask])
    highlights = np.maximum(light - baseline - .05, 0) * mask
    shadows = np.maximum(baseline - light - .05, 0) * mask
    grid = []
    for rows in np.array_split(np.arange(size[1]), 3):
        for cols in np.array_split(np.arange(size[0]), 3):
            area = np.ix_(rows, cols)
            seen, neighbors = mask[area], valid[area]
            grid.append({"luma": _round(light[area][seen].mean()) if seen.any() else None,
                         "detail": _round(fine[area][neighbors].mean()) if neighbors.any() else None})
    rgb = px[..., :3]
    chroma = (rgb.max(axis=2) - rgb.min(axis=2)) / 255
    vivid = np.maximum(chroma - np.median(chroma[mask]) - .06, 0) * mask
    result.update(chromaCenter=_center(vivid), activityCenter=_center(activity), brightCenter=_center(highlights),
                  darkCenter=_center(shadows), grid=grid, edges=edges,
                  texture=[edges["contrast"], mid["contrast"], large["contrast"]],
                  quietFraction=_round((activity[valid] < .045).mean()) if valid.any() else None)
    return result


def visual_prompt(profiles):
    guidance = (
            "study 为可选实测。primaryRegions 优先参考主角，unseparated 或 partialOverlap 时核对多人、遮挡。"
            "wardrobe 上下、内外色块可能是阴影，结合图像核对上下装、外套和内搭。accents 是局部高彩候选，核对唇妆、眼部、配饰与手部，勿当成确定物件。"
            "light 比较主体与背景、左右、轮廓与内部亮度；sharedTintRGB 为共同偏色候选，勿当固有色。faceLight 看明暗边界，核对侧光、逆光与直闪。"
            "对比 subject 和 background 的锐度、残差与双轴模糊保留率，区分颗粒、柔焦与拖影。frame 的暗细线、平涂和硬边比例辅助核对线稿、水彩、厚涂和笔触。"
            "结合 pose 肩髋、腕部和 convergence 汇聚点核对姿态、镜头远近与俯仰。faceMaskConflict 表示脸框与分区冲突，faceMaskOnly 无可靠五官。"
            "仅描述原图支持的特征，迁移时保留主次色、布光与质感关系，勿照搬人物身份、服装或姿势。"
    ) if any(p.get("study") for p in profiles) else ""
    return ("\n【空间实测】按输入图顺序，坐标从左上到右下归一化。grid 为从左到右、从上到下的九宫格，"
            "luma 为亮度，detail 为相邻亮度差。activityCenter 是局部反差重心，brightCenter、darkCenter "
            "是亮暗偏差重心，chromaCenter 为相对高彩区域重心。quietFraction 为低反差面积比例。texture 是间隔 1、4、16 像素的平均亮度差。"
            "edgeDensity 为边缘密度，strongFraction 为其中强边比例，horizontalFraction 为水平边响应比例。"
            "colorCells 是每种候选色的近似匹配点在九宫格内的分布，各色分别归一化，不代表全图面积。说明点缀色出现在哪里。"
            + guidance +
            "personRegions 为人物分区估计，tones 按暗、中、亮排序，share 为高置信像素占全图比例。比较头发、面部、身体皮肤、服装与背景的明暗和色彩关系。遮挡、插画与多人可能混区，不推断固有肤色。"
            "portrait 为候选主脸，box 是归一化左上右下。faceTones 为脸区暗、中、亮三档。结合原图描述脸部占幅、眼线倾角、左右面颊明暗与色偏、眼周反差、唇区点色，"
            "对照下方和两侧采样分析衣饰与环境如何衬托人物。采样可能混入遮挡，不直接当作肤色、虹膜、唇膏或服饰色，不推断身份。"
            "attention.peaks 为局部对比峰值，xy 归一化，可能落在边缘。mirrorX 是左右镜像亮度相关系数。"
            "axes 是长直线方向候选，edgeAngles 为水平、右下斜、垂直、右上斜四向响应。"
            "请结合图像核对对称性、引导线、细密纹理与反光分布。brightGlints 是局部亮斑面积比，"
            "microContrast 为细纹反差，高亮不一定是金属，显著点不一定是主体。"
            "结合图像说明亮暗位置、留白、边缘软硬和各区细节变化。不要照抄数值，不能仅据此推断主体、"
            "光源方向、景深或材料。null 表示证据不足。\n" + json.dumps(profiles, separators=(",", ":")))
