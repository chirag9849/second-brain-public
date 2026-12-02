"""Taking a picture of one rectangle of the screen and getting it ready to send.
Pictures live in memory only. Nothing here writes one to disk."""
from __future__ import annotations

import io
import math
import threading

import numpy as np
from PIL import Image

_local = threading.local()


def _grabber():
    # mss keeps device handles that belong to the thread that made them.
    sct = getattr(_local, "sct", None)
    if sct is None:
        import mss
        sct = _local.sct = mss.mss()
    return sct


def grab(rect: tuple[int, int, int, int]) -> Image.Image:
    """The pixels inside rect (left, top, right, bottom; physical pixels)."""
    left, top, right, bottom = rect
    shot = _grabber().grab({"left": left, "top": top,
                            "width": right - left, "height": bottom - top})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def thumb(img: Image.Image, width: int = 192) -> np.ndarray:
    """A small grey copy for comparing two moments. A blinking cursor or one changed
    word is far below one pixel at this size; a scroll or a new page is not."""
    height = max(1, round(img.height * width / max(1, img.width)))
    small = img.convert("L").resize((width, height), Image.BILINEAR)
    return np.asarray(small, dtype=np.int16)


def changed_fraction(a: np.ndarray | None, b: np.ndarray | None, level: int = 24) -> float:
    """Share of the picture that differs by more than `level` grey steps (0 to 1)."""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    return float(np.count_nonzero(np.abs(a - b) > level)) / a.size


def mostly_black(t: np.ndarray, level: int = 12, share: float = 0.97) -> bool:
    """Protected video and windows that hide themselves from capture come out black."""
    return float(np.count_nonzero(t < level)) / t.size >= share


def shrink(img: Image.Image, long_edge: int = 1280) -> Image.Image:
    longest = max(img.size)
    if longest <= long_edge:
        return img
    scale = long_edge / longest
    return img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                      Image.LANCZOS)


def png_bytes(img: Image.Image) -> bytes:
    """PNG, not JPEG: JPEG blurs small text, and text is what gets read."""
    out = io.BytesIO()
    img.save(out, format="PNG", compress_level=6)
    return out.getvalue()


def image_tokens(size: tuple[int, int]) -> int:
    """What Claude charges for a picture this size: one token per 28x28 block."""
    return math.ceil(size[0] / 28) * math.ceil(size[1] / 28)
