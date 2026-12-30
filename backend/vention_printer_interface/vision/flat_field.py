"""Even-lighting correction (flat field) for the science camera.

The light on the bed isn't even: in a real print the powder is brightest at the left, shadowed at
the top right, and tinted at the edges. One photo of a BLANK surface measures that per color, and
every later still of the same size is divided by it.

It must be learned from a blank surface only. In real print photos stray ink darkens the powder
around the part; learning from those would erase the misfires people look for, so any photo with
marks is refused. The photo as taken is never changed: the correction goes into the registered copy.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

ROWS, COLS = 18, 32
MIN_LEVEL = 40.0  # median gray below this: too little signal
MAX_LEVEL = 190.0  # a real over-bright photo flattened at 199 of 255, hiding the shading
DARK_SPECK = 0.85  # a pixel this far below its tile's median is a mark
MAX_SPECKS = 0.005  # real photos: blank powder 0.1 %, layers with stray ink 1-4 %
MAX_MISFIT = 0.10  # lighting is smooth: a real blank layer is within 7 %, a printed part 62 % off


@dataclass(frozen=True)
class FlatField:
    version: str
    image_size: tuple[int, int]  # width, height
    gain: np.ndarray  # ROWS x COLS x 3 (B, G, R)
    unevenness: float  # of the blank photo, before correction

    def summary(self) -> dict[str, Any]:
        return {"version": self.version, "image_size": list(self.image_size),
                "unevenness": round(self.unevenness, 4)}


def _tiles(image: np.ndarray) -> np.ndarray:
    """Median color per tile (medians ignore powder grain and specks)."""
    h, w = image.shape[:2]
    ys = np.linspace(0, h, ROWS + 1).astype(int)
    xs = np.linspace(0, w, COLS + 1).astype(int)
    return np.array([[np.median(image[ys[r]:ys[r + 1], xs[c]:xs[c + 1]].reshape(-1, 3), axis=0)
                      for c in range(COLS)] for r in range(ROWS)], float)


def unevenness(image: np.ndarray) -> float:
    """(95th - 5th percentile) / median of the tile brightness: 0 = perfectly even."""
    lo, mid, hi = np.percentile(_tiles(image).mean(axis=2), [5, 50, 95])
    return float((hi - lo) / max(mid, 1.0))


def _specks(image: np.ndarray, gray_tiles: np.ndarray) -> float:
    import cv2

    h, w = image.shape[:2]
    local = cv2.resize(gray_tiles.astype(np.float32), (w, h), interpolation=cv2.INTER_NEAREST)
    return float((image.mean(axis=2) < DARK_SPECK * local).mean())


def _misfit(gray_tiles: np.ndarray) -> float:
    """Largest relative distance of any tile from a smooth (4th-order) surface."""
    y, x = np.mgrid[-1:1:ROWS * 1j, -1:1:COLS * 1j]
    basis = np.stack([(x**i * y**j).ravel() for i in range(5) for j in range(5 - i)], axis=-1)
    coef, *_ = np.linalg.lstsq(basis, gray_tiles.ravel(), rcond=None)
    fit = np.maximum(basis @ coef, 1.0)
    return float(np.abs(gray_tiles.ravel() / fit - 1.0).max())


def build_flat_field(image: np.ndarray, version: str) -> FlatField:
    """Learn the correction from a photo of a blank surface. ValueError says what to fix."""
    tiles = _tiles(image)
    gray = tiles.mean(axis=2)
    if float(np.median(gray)) < MIN_LEVEL:
        raise ValueError("the photo is too dark: raise the exposure in Camera settings")
    if _specks(image, gray) > MAX_SPECKS or _misfit(gray) > MAX_MISFIT:
        raise ValueError("the surface isn't blank and flat (marks, edges, stray ink or loose "
                         "powder): use clean, plain white paper that fills the photo")
    if float(tiles.max()) > MAX_LEVEL:
        raise ValueError("the photo is too bright, which hides the uneven lighting: lower the "
                         "exposure in Camera settings")
    h, w = image.shape[:2]
    gain = np.median(tiles, axis=(0, 1)) / np.maximum(tiles, 1.0)
    return FlatField(version, (int(w), int(h)), gain, unevenness(image))


def apply_flat_field(image: np.ndarray, ff: FlatField) -> tuple[np.ndarray, str | None]:
    """``(corrected copy, None)``, or ``(image, reason)`` when it was learned at another size."""
    import cv2

    h, w = image.shape[:2]
    if (w, h) != tuple(ff.image_size):
        fw, fh = ff.image_size
        return image, (f"photo is {w}x{h} but the lighting correction was made on {fw}x{fh} "
                       "photos; not corrected")
    gain = cv2.resize(ff.gain.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
    out: np.ndarray = np.clip(np.rint(image * gain), 0, 255).astype(np.uint8)
    return out, None


def save_flat_field(path: Path, ff: FlatField) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**ff.summary(), "gain": ff.gain.round(5).tolist()}),
                   encoding="utf-8")
    os.replace(tmp, path)


def load_flat_field(path: Path | None) -> FlatField | None:
    """The saved correction, or None when there is none or the file is unusable (logged)."""
    if path is None or not path.exists():
        return None
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        gain = np.asarray(d["gain"], float)
        if gain.shape != (ROWS, COLS, 3) or not np.isfinite(gain).all() or gain.min() <= 0:
            raise ValueError("bad gain table")
        w, h = d["image_size"]
        return FlatField(str(d["version"]), (int(w), int(h)), gain, float(d["unevenness"]))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("can't read the lighting correction %s (%s); photos are not corrected",
                    path, exc)
        return None


__all__ = ["FlatField", "apply_flat_field", "build_flat_field", "load_flat_field",
           "save_flat_field", "unevenness"]
