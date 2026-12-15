"""Local portrait lighting and color samples. No identity features."""
from pathlib import Path

import numpy as np
from PIL import Image

from .segmentation import supports_face

MODEL = Path(__file__).with_name("models") / "face_detection_yunet_2023mar.onnx"


def available():
    try:
        import cv2
    except (ImportError, OSError):
        return False
    return hasattr(cv2, "FaceDetectorYN") and MODEL.is_file()


def _detect(rgb):
    import cv2

    # The detector has mutable input dimensions. Keep it local to each request.
    detector = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), .83)
    h, w = rgb.shape[:2]
    for side in (640, 320):
        scale = min(1, side / max(w, h))
        size = round(w * scale), round(h * scale)
        frame = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA) if scale < 1 else rgb
        detector.setInputSize(size)
        rows = detector.detect(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))[1]
        if rows is not None:
            for row in sorted(rows, key=lambda r: -r[2] * r[3]):
                points = row[:14].reshape(7, 2) * [w / size[0], h / size[1]]
                yield points, float(row[-1])
        if max(w, h) <= 320:
            break


def _measure(rgb, visible, points, score):
    h, w = visible.shape
    origin, extent, left, right, nose, lip1, lip2 = points
    lo, hi = np.maximum(origin, 0), np.minimum(origin + extent, [w, h])
    if min(hi - lo) < 24:
        return None
    distance = np.linalg.norm(right - left)
    if distance < 8:
        return None
    # Use the eye line as the local horizontal, including tilted portraits.
    down = np.array([left[1] - right[1], right[0] - left[0]]) / distance
    mouth = (lip1 + lip2) / 2
    depth = (mouth - (left + right) / 2) @ down
    if not .35 * distance < depth < 2 * distance:
        return None

    def sample(center, radius):
        x, y = np.round(center).astype(int)
        if not (0 <= x < w and 0 <= y < h and visible[y, x]):
            return None
        r = max(1, round(radius * distance))
        area = np.s_[max(0, y-r):y+r+1, max(0, x-r):x+r+1]
        mask = visible[area]
        if mask.mean() < .8:
            return None
        pixels = rgb[area][mask]
        luma = pixels @ [.2126, .7152, .0722]
        color = pixels[np.argsort(luma)[len(luma)//2]]
        return {"hex": "#%02X%02X%02X" % tuple(color),
                "luma": round(float(np.median(luma)) / 255, 4),
                "contrast": round(float(np.ptp(np.percentile(luma, [10, 90]))) / 255, 4)}

    cheeks = [sample(p + down * depth * .52, .103) for p in (left, right)]
    if not any(cheeks) or not sample(nose, .06):
        return None
    # A central ellipse limits hair and background contamination. Keep actual
    # sampled colors at the 10th, 50th and 90th luma percentiles.
    yy, xx = np.ogrid[:h, :w]
    cx, cy = origin + extent * .5
    inside = ((xx - cx) / (.36 * extent[0]))**2 + ((yy - cy) / (.40 * extent[1]))**2 <= 1
    pixels = rgb[inside & visible]
    if len(pixels) < 64:
        return None
    order = np.argsort(pixels @ [.2126, .7152, .0722])
    tones = ["#%02X%02X%02X" % tuple(pixels[order[int(q * len(order))]]) for q in (.1, .5, .9)]
    return {"faceTones": tones,
            "box": np.round(np.r_[lo, hi] / [w, h, w, h], 4).tolist(),
            "score": round(score, 3),
            "mouthXY": np.round(mouth / [w, h], 4).tolist() if np.all((mouth >= 0) & (mouth < [w, h])) else None,
            "eyeLine": [np.round(p / [w, h], 4).tolist()
                        if 0 <= p[0] < w and 0 <= p[1] < h else None for p in (left, right)],
            "eyeRegions": [sample(p, .13) for p in (left, right)],
            "cheeks": cheeks, "mouthRegion": sample(mouth, .065),
            "belowFace": sample(mouth + down * depth * 1.55, .32),
            "sideRegions": [sample([x, nose[1]], .23)
                            for x in (origin[0] - extent[0]*.45, origin[0] + extent[0]*1.45)]}


def portrait(image, labels=None):
    if min(image.size) < 32 or not available():
        return None
    scale = min(1, 640 / max(image.size))
    size = tuple(max(1, round(n * scale)) for n in image.size)
    if min(size) < 32:
        return None
    rgba = np.asarray(image.resize(size, Image.Resampling.BOX).convert("RGBA"))
    visible = rgba[..., 3] >= 128
    rgb = np.where(visible[..., None], rgba[..., :3], 127)
    for points, score in _detect(rgb):
        result = _measure(rgb, visible, points, score)
        if result and supports_face(result["box"], labels):
            return result
    return None
