"""Diff map: the amplified difference between two bed photos.

The overhead camera is fixed, so subtracting two photos shows exactly what changed on the bed:
- two stages of one layer (``post_heat - post_jet``: what heating did; ``post_jet - pre_jet``:
  where binder landed), or
- the same stage on consecutive layers (what the recoat + print of one layer changed: powder
  movement, recoater streaks, short spreads, a shifted part).

It needs no bed calibration, so it works on every recorded run. The map is mid-grey where
nothing changed, darker where the later photo is darker, lighter where it is lighter
(``128 + gain * diff``).
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

CHANGED_LEVELS = 8.0  # a pixel moved this many grey levels or more = "changed"
SCORE_WIDTH = 480  # scores are computed on photos scaled to this width (fast, noise-robust)


def _gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img.astype(np.float32)


def signed_diff(before: np.ndarray, after: np.ndarray, blur: int = 9) -> np.ndarray:
    """after - before (grey levels, float32), lightly blurred to suppress sensor noise. A photo of
    a different size is resized to the first one's."""
    a, b = _gray(before), _gray(after)
    if b.shape != a.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
    if blur > 1:
        k = blur | 1
        a, b = cv2.GaussianBlur(a, (k, k), 0), cv2.GaussianBlur(b, (k, k), 0)
    out: np.ndarray = np.asarray(b - a, dtype=np.float32)
    return out


def diff_image(before: np.ndarray, after: np.ndarray, *, gain: float = 4.0, blur: int = 9,
               max_w: int = 1920) -> np.ndarray:
    """The map as an 8-bit image: 128 = unchanged."""
    d = signed_diff(before, after, blur)
    img: np.ndarray = np.clip(128.0 + gain * d, 0, 255).astype(np.uint8)
    if img.shape[1] > max_w:
        h = round(img.shape[0] * max_w / img.shape[1])
        img = np.asarray(cv2.resize(img, (max_w, h), interpolation=cv2.INTER_AREA))
    return img


def change_score(before: np.ndarray, after: np.ndarray) -> dict[str, float]:
    """How much changed between two photos, for ranking layers across a run."""
    a = _gray(before)
    if a.shape[1] > SCORE_WIDTH:
        s = SCORE_WIDTH / a.shape[1]
        size = (SCORE_WIDTH, max(1, round(a.shape[0] * s)))
        a = cv2.resize(a, size, interpolation=cv2.INTER_AREA)
        b = cv2.resize(_gray(after), size, interpolation=cv2.INTER_AREA)
    else:
        b = _gray(after)
    d = signed_diff(a, b, blur=5)
    ad = np.abs(d)
    return {
        "mean": round(float(d.mean()), 2),
        "p1": round(float(np.percentile(d, 1)), 2),
        "p99": round(float(np.percentile(d, 99)), 2),
        "p99_abs": round(float(np.percentile(ad, 99)), 2),
        "changed_frac": round(float((ad >= CHANGED_LEVELS).mean()), 4),
    }


def encode_png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("could not encode the diff map")
    return bytes(buf)


def score_rows(records: list[dict[str, Any]], stage: str, ref_stage: str | None,
               load: Any) -> list[dict[str, Any]]:
    """Per layer: ``stage`` vs ``ref_stage`` of the same layer, or (no ref_stage) ``stage`` vs the
    same stage on the previous layer that has it. ``load(record)`` returns the image or None."""
    by: dict[str, dict[int, dict[str, Any]]] = {}
    for r in records:
        if r.get("registered"):
            by.setdefault(str(r.get("stage")), {})[int(r["layer"])] = r
    cur = by.get(stage, {})
    rows: list[dict[str, Any]] = []
    prev: dict[str, Any] | None = None
    for layer in sorted(cur):
        if ref_stage:
            ref = by.get(ref_stage, {}).get(layer)
        else:
            ref, prev = prev, cur[layer]
        if ref is None:
            continue
        a, b = load(ref), load(cur[layer])
        if a is None or b is None:
            continue
        rows.append({"layer": layer, "cad_layer": cur[layer].get("cad_layer"),
                     "ref_layer": int(ref["layer"]), **change_score(a, b)})
    return rows
