"""Optional MediaPipe pose landmarks, with aspect-preserving full-frame input."""

import hashlib
import io
import os
import threading
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

MODEL = Path(os.getenv("STYLECARD_POSE_MODEL", "~/.cache/coco-stylecard/pose.tflite")).expanduser()
SHA = "ad6cfd3c903eb31a4ee788b809e45ecf9fa69923b69b9f3f2d9ae616ff433e58"
_LOCK = threading.Lock()


def install():
    from tempfile import NamedTemporaryFile
    from urllib.request import urlopen

    url = (
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
        "pose_landmarker_lite/float16/1/pose_landmarker_lite.task"
    )
    with urlopen(url, timeout=60) as response:
        raw = response.read(8_000_000)
    if hashlib.sha256(raw).hexdigest() != "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a":
        raise ValueError("Unexpected pose archive")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        data = archive.read("pose_landmarks_detector.tflite")
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("Unexpected pose model")
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=MODEL.parent, delete=False) as temp:
        temp.write(data)
    os.replace(temp.name, MODEL)
    _runtime.cache_clear()


@lru_cache(maxsize=1)
def _runtime():
    if not MODEL.is_file():
        return None
    try:
        from ai_edge_litert.interpreter import Interpreter

        data = MODEL.read_bytes()
        if hashlib.sha256(data).hexdigest() == SHA:
            model = Interpreter(model_content=data, num_threads=2)
            model.allocate_tensors()
            return model
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def available():
    return _runtime() is not None


def estimate(image, labels, face):
    model = _runtime()
    if model is None:
        return None, None
    scale = 256 / max(image.size)
    w, h = (max(1, round(n * scale)) for n in image.size)
    x, y = (256 - w) // 2, (256 - h) // 2
    frame = Image.new("RGB", (256, 256))
    tile = image.resize((w, h)).convert("RGBA")
    frame.paste(tile, (x, y), tile)
    with _LOCK:
        model.set_tensor(model.get_input_details()[0]["index"], np.asarray(frame, np.float32)[None] / 255)
        model.invoke()
        raw, score, mask = [model.get_tensor(t["index"])[0] for t in model.get_output_details()[:3]]
    if score[0] < 0.7:
        return None, None
    points = raw.reshape(-1, 5)
    xy = (points[:, :2] - [x, y]) / [w, h]
    shoulders, hips = xy[[11, 12]].mean(0), xy[[23, 24]].mean(0)
    if not np.isfinite(xy).all() or np.linalg.norm(hips - shoulders) < 0.09:
        return None, None
    if np.any((shoulders < 0) | (shoulders > 1)):
        return None, None
    if face:
        l, t, r, b = face["box"]
        if l <= shoulders[0] <= r and t <= shoulders[1] <= b:
            return None, None
        if np.linalg.norm(xy[0] - [(l + r) / 2, (t + b) / 2]) > max(0.13, 0.65 * max(r - l, b - t)):
            return None, None
    crop = Image.fromarray(mask[y : y + h, x : x + w, 0])
    main = np.asarray(crop.resize((256, 256), Image.Resampling.BILINEAR)) > -0.5
    people = (labels >= 1) & (labels <= 4)
    overlap = np.count_nonzero(main & people)
    if overlap < 0.38 * people.sum() or overlap < 0.45 * main.sum():
        return None, None
    result = {"score": round(float(score[0]), 3), "shoulders": shoulders.round(4).tolist()}
    if np.all((hips >= 0) & (hips <= 1)) and points[[23, 24], 4].min() > 0:
        result["hips"] = hips.round(4).tolist()
        result["leanDeg"] = round(
            float(np.degrees(np.arctan2((shoulders[0] - hips[0]) * w, (hips[1] - shoulders[1]) * h))), 1
        )
    for name, j in (("wristA", 15), ("wristB", 16)):
        if points[j, 3:].min() > 0.5 and np.all((xy[j] >= 0) & (xy[j] <= 1)):
            u, v = np.minimum((xy[j] * 256).astype(int), 255)
            hand = labels[max(0, v - 10) : v + 11, max(0, u - 10) : u + 11]
            if (hand == 2).mean() >= 0.08:
                result[name] = xy[j].round(4).tolist()
    return result, main


if __name__ == "__main__":
    install()
    print(MODEL)
