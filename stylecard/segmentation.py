"""Optional offline MediaPipe SelfieMulticlass measurements."""
import hashlib
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/"
       "selfie_multiclass_256x256/float32/1/selfie_multiclass_256x256.tflite")
SHA = "c6748b1253a99067ef71f7e26ca71096cd449baefa8f101900ea23016507e0e0"
MODEL = Path(os.getenv("STYLECARD_SEGMENT_MODEL", "~/.cache/coco-stylecard/selfie.tflite")).expanduser()
LABELS = ("background", "hair", "bodySkin", "faceSkin", "clothes", "other")
_LOCK = Lock()


def install():
    from tempfile import NamedTemporaryFile
    from urllib.request import urlopen

    with urlopen(URL, timeout=60) as response:
        data = response.read(20_000_000)
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("Unexpected segmentation model checksum")
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=MODEL.parent, delete=False) as temp:
        temp.write(data)
    os.replace(temp.name, MODEL)


@lru_cache(maxsize=1)
def _runtime():
    if not MODEL.is_file():
        return None
    try:
        from ai_edge_litert.interpreter import Interpreter
        data = MODEL.read_bytes()
        if hashlib.sha256(data).hexdigest() != SHA:
            return None
        model = Interpreter(model_content=data, num_threads=2)
        model.allocate_tensors()
        return model
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def available():
    return _runtime() is not None


def _regions(rgb, labels):
    # Ignore isolated predictions. Clothing alone often fires on textured objects.
    counts = np.bincount(labels.ravel(), minlength=7)
    area = counts[:6].sum()
    if area < 1024 or counts[1:5].sum() < .05 * area:
        return None
    if max(counts[1], counts[3]) < .005 * area or counts[2:5].sum() < .02 * area:
        return None
    if counts[4] < .01 * area and min(counts[1], counts[3]) < .005 * area:
        return None
    result = {}
    for i, name in enumerate(LABELS[:-1]):
        if counts[i] < max(64, area * .002):
            continue
        mask = labels == i
        pixels = rgb[mask]
        luma = pixels @ [.2126, .7152, .0722]
        order = np.argsort(luma)
        tones = ["#%02X%02X%02X" % tuple(pixels[order[int(q * len(order))]]) for q in (.1, .5, .9)]
        y, x = np.nonzero(mask)
        result[name] = {"share": round(float(counts[i] / labels.size), 5), "tones": tones,
                        "center": [round(float((x.mean()+.5) / mask.shape[1]), 4),
                                   round(float((y.mean()+.5) / mask.shape[0]), 4)]}
    return result


def segment(image):
    if min(image.size) < 32 or not available():
        return None, None
    rgba = np.asarray(image.resize((256, 256), Image.Resampling.BOX).convert("RGBA"))
    visible = rgba[..., 3] >= 128
    if visible.mean() < .05:
        return None, None
    rgb = np.where(visible[..., None], rgba[..., :3], 127)
    model = _runtime()
    # LiteRT reuses tensor buffers. Copy the output before releasing the lock.
    with _LOCK:
        model.set_tensor(model.get_input_details()[0]["index"], rgb[None].astype(np.float32) / 127.5 - 1)
        model.invoke()
        logits = model.get_tensor(model.get_output_details()[0]["index"])[0]
    weights = np.exp(logits - logits.max(axis=-1, keepdims=True))
    labels = weights.argmax(axis=-1)
    labels[(weights.sum(axis=-1) > 1 / .55) | ~visible] = 6
    regions = _regions(rgb, labels)
    return regions, labels if regions else None


def supports_face(box, labels):
    # Only veto background detections when there is positive face evidence elsewhere.
    if labels is None or np.count_nonzero(labels == 3) < 128:
        return True
    h, w = labels.shape
    x, y, r, b = np.rint(np.array(box) * [w, h, w, h]).astype(int)
    patch = labels[y:b, x:r]
    return not patch.size or (patch == 0).mean() < .8 or (patch == 3).mean() > .03


if __name__ == "__main__":
    install()
    print(MODEL)
