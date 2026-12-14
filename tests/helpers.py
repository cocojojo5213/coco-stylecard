import numpy as np

from stylecard.color import hex_to_rgb

NAVY = "#1F2A44"
BEIGE = "#E8DCC0"
BLUE = "#4A6FA5"
ORANGE = "#E8742A"


def make_pixels(regions, noise: float = 6, seed: int = 1, alpha: int = 255) -> np.ndarray:
    """RGBA pixels made of (hex, pixel_count) regions with ±noise per channel, like a real photo."""
    rng = np.random.default_rng(seed)
    blocks = []
    for hex_, count in regions:
        base = np.array(hex_to_rgb(hex_), dtype=np.float64)
        rgb = np.clip(np.round(base + rng.uniform(-noise, noise, (count, 3))), 0, 255)
        blocks.append(np.column_stack([rgb, np.full(count, alpha)]))
    return np.vstack(blocks).astype(np.uint8)


def scene() -> np.ndarray:
    return make_pixels([(NAVY, 60000), (BEIGE, 30000), (BLUE, 9000), (ORANGE, 1000)])
