"""Scale-specific visual evidence for detail mode, independent of the global palette."""

import numpy as np
from PIL import Image

from . import pose
from .segmentation import _regions


def _hex(pixel):
    return "#" + bytes(pixel).hex().upper()


def _point(x, y):
    return [round(float(x), 4), round(float(y), 4)]


def _texture(gray, mask):
    import cv2

    # Erode before using derivatives so a cutout's border cannot become grain.
    inner = cv2.erode(mask.astype("uint8"), np.ones((5, 5), "uint8")).astype(bool)
    if inner.sum() < 64:
        return None
    blur = cv2.GaussianBlur(gray, (3, 3), 0.9)
    dx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, scale=0.125)
    dy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, scale=0.125)
    mag = np.hypot(dx, dy)
    smooth = inner & (mag < 0.025)
    strong = inner & (mag > 0.08)
    # Narrow dark strokes between two lighter neighbors, in either direction.
    stroke = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, np.ones((3, 3), "uint8"))

    # Fine-to-coarse gradient ratios per axis. Orientation alone is ambiguous.
    def detail_ratio(axis):
        a, b = (1, 0) if axis == 0 else (0, 1)
        fine = np.abs(cv2.Sobel(gray, cv2.CV_32F, a, b))[inner].mean()
        broad = np.abs(cv2.Sobel(cv2.GaussianBlur(gray, (5, 5), 1.4), cv2.CV_32F, a, b))[inner].mean()
        return round(float(broad / fine), 4) if fine > 0.02 else None

    return {
        "blurRetentionXY": [detail_ratio(0), detail_ratio(1)],
        "fineResidual": round(float(np.abs(gray - blur)[smooth].mean()), 5) if smooth.sum() >= 64 else None,
        "sharpness": round(float(np.abs(cv2.Laplacian(gray, cv2.CV_32F))[inner].mean()), 5),
        "flatShare": round(float(((mag < 0.012) & (np.abs(gray - blur) < 0.01))[inner].mean()), 4),
        "inkShare": round(float((stroke[inner] > 0.10).mean()), 4),
        "hardEdgeShare": round(float(strong[inner].mean()), 4),
        "horizontalEdgeShare": round(float((np.abs(dx[strong]) < np.abs(dy[strong])).mean()), 4)
        if strong.sum() >= 30
        else None,
    }


def _perspective(gray, visible):
    import cv2

    h, w = gray.shape
    edges = cv2.Canny((gray * 255).astype("uint8"), 55, 140)
    edges[~cv2.erode(visible.astype("uint8"), np.ones((5, 5), "uint8")).astype(bool)] = 0
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 25, minLineLength=max(w, h) * 0.16, maxLineGap=6)
    if lines is None:
        return None
    # Converging diagonals on opposite sides. Avoid counting a single corner.
    segments = lines[:60, 0].astype(float) / [w, h, w, h]
    x, y, r, b = segments.T
    slope = (r - x) / np.where(abs(b - y) > 0.10, b - y, np.inf)
    intercept = x - slope * y
    votes = []
    for i in np.flatnonzero((slope < -0.09) & (slope > -2)):
        for j in np.flatnonzero((slope > 0.09) & (slope < 2)):
            vy = (intercept[j] - intercept[i]) / (slope[i] - slope[j])
            vx = slope[i] * vy + intercept[i]
            if 0 <= vx <= 1 and -0.5 <= vy <= 1.5 and abs((x[i] + r[i] - x[j] - r[j]) / 2) > 0.18:
                votes.append([vx, vy])
    if len(votes) < 4:
        return None
    votes = np.array(votes)
    bins, _, _ = np.histogram2d(*votes.T, bins=(10, 20), range=((0, 1), (-0.5, 1.5)))
    center = (np.array(np.unravel_index(bins.argmax(), bins.shape)) + 0.5) / 10 - [0, 0.5]
    cluster = votes[np.linalg.norm(votes - center, axis=1) < 0.1]
    if len(cluster) >= max(4, 0.3 * len(votes)):
        return _point(*np.median(cluster, axis=0))


def _accent(rgb, mask):
    # Require a small contiguous patch, not one saturated noise pixel.
    import cv2

    chroma = np.ptp(rgb, axis=2)
    if mask.sum() < 8:
        return None
    threshold = max(32, np.percentile(chroma[mask], 85))
    valid = mask & (chroma >= threshold)
    valid &= cv2.boxFilter(valid.astype("uint8"), -1, (3, 3), normalize=False) >= 3
    if not valid.any():
        return None
    y, x = np.nonzero(valid)
    j = np.argsort(chroma[valid])[int(len(x) * 0.85)]
    return {
        "hex": _hex(rgb[y[j], x[j]]),
        "xy": _point((x[j] + 0.5) / mask.shape[1], (y[j] + 0.5) / mask.shape[0]),
    }


def _wardrobe(rgb, mask, body):
    y, x = np.nonzero(mask)
    if len(x) < 100:
        return {}
    coords = (np.column_stack((x, y)) + 0.5) / 256
    axis = np.array([0.0, 1.0])
    if body and "hips" in body:
        axis = np.subtract(body["hips"], body["shoulders"])
    along = coords @ axis
    pixels = rgb[mask]
    colors = pixels.astype(float)

    # Choose a spatial split by variance reduction, not a fixed waist height.
    def split(values):
        best = (0, None)
        for t in np.quantile(values, np.arange(0.15, 0.9, 0.05)):
            a = values < t
            if min(a.sum(), (~a).sum()) < 32:
                continue
            diff = colors[a].mean(0) - colors[~a].mean(0)
            gain = a.mean() * (1 - a.mean()) * (diff @ diff)
            if gain > best[0]:
                best = gain, a
        return best

    def piece(selected):
        p = pixels[selected]
        mid = p[np.argmin(np.linalg.norm(p - np.median(p, axis=0), axis=1))]
        return {
            "hex": _hex(mid),
            "fraction": round(float(selected.mean()), 4),
            "center": _point(*coords[selected].mean(0)),
        }

    total = colors.var(0).sum()
    result = {"overall": piece(np.ones(len(x), bool))}
    # Keep a small panel color (tie, collar or contrasting layer) even if
    # the whole region has no convincing horizontal boundary.
    bins, index, count = np.unique(pixels // 48, axis=0, return_inverse=True, return_counts=True)
    index = index.ravel()
    palette = []
    for j in count.argsort()[::-1]:
        if count[j] < max(16, 0.035 * len(x)):
            break
        if all(np.linalg.norm(bins[j].astype(float) - bins[k]) >= 2 for k in palette):
            palette.append(j)
        if len(palette) == 3:
            break
    if len(palette) > 1:
        result["patches"] = [piece(index == j) for j in palette]
    if total < 250:
        return result
    gain, a = split(along)
    if gain > max(260, total * 0.23):
        result.update(upper=piece(a), lower=piece(~a))
    # Compare the central panel with the sides, where an open jacket may appear.
    across = coords @ [-axis[1], axis[0]]
    middle = abs(across - np.median(across)) < np.ptp(across) * 0.16
    if min(middle.sum(), (~middle).sum()) >= 40:
        diff = colors[middle].mean(0) - colors[~middle].mean(0)
        if (diff @ diff) * middle.mean() * (1 - middle.mean()) > max(200, total * 0.12):
            result.update(centerPanel=piece(middle), outerPanel=piece(~middle))
    return result


def _lighting(rgb, subject, bg):
    import cv2

    gray = (rgb @ [0.2126, 0.7152, 0.0722]) / 255
    data = {"clipped": round(float((gray[subject] > 0.97).mean()), 4)}
    x = np.nonzero(subject)[1]
    left = subject & (np.arange(256) < np.median(x))
    right = subject & ~left
    if min(left.sum(), right.sum()) >= 32:
        data["leftMinusRight"] = round(float(gray[left].mean() - gray[right].mean()), 4)
    near = cv2.dilate(bg.astype("uint8"), np.ones((9, 9), "uint8")).astype(bool)
    rim = subject & near
    if min(rim.sum(), (subject & ~near).sum()) > 40:
        data["rimMinusCore"] = round(
            float(np.percentile(gray[rim], 85) - np.percentile(gray[subject & ~near], 85)), 4
        )
    if bg.sum() >= 128:
        data["subjectMinusBackground"] = round(float(gray[subject].mean() - gray[bg].mean()), 4)
        # Bright near-neutral samples can reveal shared tint, but also colored materials.
        shifts = []
        for mask in (subject, bg):
            patch = rgb[
                mask
                & (gray >= np.percentile(gray[mask], 75))
                & (gray > 0.22)
                & (gray < 0.96)
                & (np.ptp(rgb, axis=2) < 90)
            ]
            if len(patch) < 64:
                break
            color = np.median(patch, axis=0)
            shifts.append(color - color.mean())
        if len(shifts) == 2 and min(map(np.linalg.norm, shifts)) > 5:
            a, b = shifts
            if a @ b > 0.8 * np.linalg.norm(a) * np.linalg.norm(b):
                data["sharedTintRGB"] = ((a + b) / 2).round(1).tolist()
    return data


def _face_light(gray, mask):
    import cv2

    y, x = np.nonzero(mask)
    area = gray[y.min() : y.max() + 1, x.min() : x.max() + 1]
    inside = mask[y.min() : y.max() + 1, x.min() : x.max() + 1]
    smooth = cv2.GaussianBlur(area, (0, 0), max(1.0, min(area.shape) / 30))
    dx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=0.125)
    dy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=0.125)
    mag = np.hypot(dx, dy)
    result = {
        "range": round(float(np.ptp(np.percentile(area[inside], [10, 90]))), 4),
        "transition": round(float(np.percentile(mag[inside], 95)), 4),
    }
    a = np.sum((dx[inside] + 1j * dy[inside]) ** 2)
    coherence = float(abs(a) / max(float(np.sum(mag[inside] ** 2)), 1e-6))
    if coherence > 0.28 and result["transition"] > 0.015:
        result["boundaryDeg"] = round(float(np.angle(a, deg=True) / 2 + 90), 1)
    return result


def study(image, labels, face):
    try:
        import cv2
    except (ImportError, OSError):
        return None
    scale = min(1, 640 / max(image.size))
    w, h = (round(n * scale) for n in image.size)
    if min(w, h) < 32:
        return None
    rgba = np.asarray(image.resize((w, h), Image.Resampling.BOX).convert("RGBA"))
    visible = rgba[..., 3] >= 128
    if visible.sum() < 128:
        return None
    rgb = rgba[..., :3]
    gray = (rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)) / 255
    data = {"frame": _texture(gray, visible), "convergence": _perspective(gray, visible)}
    if labels is None:
        if not face:
            return data
        # Still measure face-local color and light with only the portrait extra.
        labels = np.full((256, 256), 6, dtype=np.uint8)
    if labels.shape != (256, 256):
        labels = cv2.resize(labels.astype("uint8"), (256, 256), interpolation=cv2.INTER_NEAREST)
    small = np.asarray(image.resize((256, 256), Image.Resampling.BOX).convert("RGB"))
    body, main = pose.estimate(image, labels, face) if (labels != 6).any() else (None, None)
    warnings = []
    subject = (labels >= 1) & (labels <= 4)
    if main is not None:
        data["pose"] = body
        data["excludedFraction"] = round(float((subject & ~main).sum() / subject.sum()), 4)
        if data["excludedFraction"] > 0.20:
            warnings.append("partialOverlap")
        subject &= main
        isolated = np.where((labels != 0) & ~main, 6, labels)
        primary = _regions(small, isolated)
        if primary:
            data["primaryRegions"] = primary
    else:
        warnings.append("unseparated")
    bg = labels == 0
    data["wardrobe"] = _wardrobe(small, subject & (labels == 4), body)
    if subject.any():
        data["light"] = _lighting(small, subject, bg)
    accents = {}
    for name, area in (
        ("subject", subject),
        ("background", bg),
        ("hair", subject & (labels == 1)),
        ("clothes", subject & (labels == 4)),
        ("face", subject & (labels == 3)),
    ):
        mask = (
            cv2.resize(area.astype("uint8"), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool) & visible
        )
        if name in ("subject", "background"):
            data[name] = _texture(gray, mask)
        if name != "subject" and (accent := _accent(rgb, mask)):
            accents[name] = accent
    yy, xx = np.ogrid[:h, :w]
    if face:
        l, t, r, b = face["box"]
        patch = labels[round(t * 256) : round(b * 256), round(l * 256) : round(r * 256)]
        if subject.any() and (not patch.size or (patch == 3).mean() < 0.1):
            warnings.append("faceMaskConflict")
        face_area = (
            ((xx / w - (l + r) / 2) / (0.4 * (r - l))) ** 2 + ((yy / h - (t + b) / 2) / (0.42 * (b - t))) ** 2
            <= 1
        ) & visible
        if face_area.sum() >= 128:
            data["faceLight"] = _face_light(gray, face_area)
        for key, center, rx, ry in [
            ("mouth", face.get("mouthXY"), 0.19, 0.085),
            *[(f"eye{i + 1}", p, 0.12, 0.07) for i, p in enumerate(face["eyeLine"])],
        ]:
            if center:
                mask = (abs(xx / w - center[0]) < rx * (r - l)) & (abs(yy / h - center[1]) < ry * (b - t))
                if accent := _accent(rgb, mask & visible):
                    accents[key] = accent
    elif (labels == 3).sum() >= 128:
        warnings.append("faceMaskOnly")
    if body:
        for key in ("wristA", "wristB"):
            if key in body:
                x, y = body[key]
                mask = (xx / w - x) ** 2 + (yy / h - y) ** 2 < 0.045**2
                if accent := _accent(rgb, mask & visible):
                    accents[key] = accent
    data.update(accents=accents, warnings=warnings)
    if not subject.any():
        data.pop("wardrobe")
        data.pop("subject")
        data.pop("background")
        data["warnings"] = ["noSegmentation"]
    return data
