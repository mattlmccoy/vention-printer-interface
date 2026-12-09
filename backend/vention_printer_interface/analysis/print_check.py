"""Per-layer print check: where did binder actually land, compared with the layer's slice?

Inputs for one printing layer:
- the registered bed photo after jetting (``post_jet``) and, if captured, before jetting
  (``pre_jet``). Binder darkens the powder, so ``pre - post`` is the jetted area; without a
  ``pre_jet`` photo the after photo alone is thresholded (less reliable on uneven lighting);
- the layer's slice page (black = print), at a known mm/px;
- optionally Meteor's swath list for that layer (``MetIndustrialSwathDetailsReq``), so coverage
  can be reported per swath.

Nothing records where the image sits on the bed or which way round, so the slice is aligned to the
jetted area: each of the 8 right-angle orientations is centroid-matched and the best overlap wins.
Everything is then measured in the slice's own frame, where columns run along the scan and rows run
across it (one row per nozzle position):

- ``coverage``: share of the part that printed; ``overspray``: binder outside the part, as a share
  of the part's area;
- ``swaths``: coverage of the part inside each swath's band of rows;
- ``streaks``: runs of rows that printed much less than their neighbours: a line along the scan
  with no binder, which is what a dead or deflected nozzle (or group) leaves.

The camera is far coarser than the nozzle pitch (720 dpi = 35 µm), so a single dead nozzle may be
invisible; groups of a few show. Thresholds are first guesses to tune on real runs.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

GOOD, CHECK = 0.92, 0.75  # coverage thresholds for the layer verdict
SWATH_LOW = 0.80  # a swath below this coverage is flagged
STREAK_RATIO = 0.55  # a row printing below this share of its neighbourhood is in a streak
MIN_ROW_PX = 6  # rows with fewer part pixels than this are not judged
OVERSPRAY_CHECK = 0.08
INK_BELOW = 250  # slice pixels darker than this carry ink (255 = no ink)


def _gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img.astype(np.float32)


def _otsu(values: np.ndarray) -> float:
    v = np.clip(values, 0, 255).astype(np.uint8)
    t, _ = cv2.threshold(v, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return float(t)


def jetted_mask(post: np.ndarray, pre: np.ndarray | None = None) -> np.ndarray:
    """Where binder landed (bool, photo frame)."""
    after = cv2.GaussianBlur(_gray(post), (5, 5), 0)
    if pre is not None and pre.shape[:2] == post.shape[:2]:
        before = cv2.GaussianBlur(_gray(pre), (5, 5), 0)
        dark = np.clip(before - after, 0, None)
        if float(dark.max()) < 12.0:  # no real change: nothing printed
            return np.zeros(dark.shape, bool)
        thr = max(_otsu(dark * (255.0 / max(float(dark.max()), 1.0))) * float(dark.max()) / 255.0,
                  8.0)
        mask = dark > thr
    else:
        darkness = 255.0 - after
        mask = darkness > _otsu(darkness)
    mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return mask.astype(bool)


def _orient(a: np.ndarray, k: int, flip: bool) -> np.ndarray:
    return np.rot90(np.fliplr(a) if flip else a, k)


def _unorient(a: np.ndarray, k: int, flip: bool) -> np.ndarray:
    b = np.rot90(a, -k)
    return np.fliplr(b) if flip else b


def _centroid(m: np.ndarray) -> tuple[float, float]:
    ys, xs = np.nonzero(m)
    return float(ys.mean()), float(xs.mean())


def _window(arr: np.ndarray, y0: int, x0: int, h: int, w: int) -> np.ndarray:
    """arr[y0:y0+h, x0:x0+w] with zero padding outside."""
    out = np.zeros((h, w), arr.dtype)
    ys, xs = max(0, y0), max(0, x0)
    ye, xe = min(arr.shape[0], y0 + h), min(arr.shape[1], x0 + w)
    if ye > ys and xe > xs:
        out[ys - y0:ye - y0, xs - x0:xe - x0] = arr[ys:ye, xs:xe]
    return out


def align_to_jetted(expected: np.ndarray, jetted: np.ndarray) -> dict[str, Any] | None:
    """Place the (page-frame, photo-scale) ``expected`` mask over the jetted area: each of the 8
    right-angle orientations is centroid-matched, the best overlap (IoU) wins. Returns
    {iou, k, flip, y0, x0, shape} (the oriented mask's top-left in the photo), or None when nothing
    was jetted."""
    if not jetted.any():
        return None
    best: dict[str, Any] | None = None
    cy, cx = _centroid(jetted)
    for k in range(4):
        for flip in (False, True):
            e = _orient(expected, k, flip)
            ey, ex = _centroid(e)
            y0, x0 = round(cy - ey), round(cx - ex)
            win = _window(jetted, y0, x0, *e.shape)
            iou = int((e & win).sum()) / max(1, int((e | win).sum()))
            if best is None or iou > best["iou"]:
                best = {"iou": iou, "k": k, "flip": flip, "y0": y0, "x0": x0, "shape": e.shape}
    return best


def to_page_frame(photo_map: np.ndarray, placement: dict[str, Any]) -> np.ndarray:
    """The photo (any per-pixel map) cut to the placed window and turned back to the page frame."""
    return _unorient(_window(photo_map, placement["y0"], placement["x0"], *placement["shape"]),
                     placement["k"], placement["flip"])


def swath_bands(swaths: list[dict[str, Any]], dpi: float) -> list[dict[str, Any]]:
    """Meteor swaths -> bands of rows in mm from the top of the image. Each swath runs from its
    first nozzle's Y to the next swath's (the last one gets the typical height)."""
    norm = [{k.lower(): v for k, v in s.items()} for s in swaths]
    ys = [float(s.get("yprintposition", 0) or 0) * 25.4 / dpi for s in norm]
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    steps = [ys[order[i + 1]] - ys[order[i]] for i in range(len(order) - 1)]
    typical = float(np.median(steps)) if steps else 0.0
    bands = []
    for n, i in enumerate(order):
        y0 = ys[i]
        y1 = ys[order[n + 1]] if n + 1 < len(order) else y0 + typical
        bands.append({"index": i + 1, "y0_mm": round(y0, 3), "y1_mm": round(y1, 3),
                      "reverse": bool(norm[i].get("isreverse")),
                      "printed_by_meteor": bool(norm[i].get("swathprinted"))})
    return sorted(bands, key=lambda b: int(b["index"]))


def check_layer(
    post: np.ndarray,
    page: np.ndarray,
    *,
    photo_mm_per_px: float,
    page_mm_per_px: float,
    pre: np.ndarray | None = None,
    swaths: list[dict[str, Any]] | None = None,
    dpi: float = 720.0,
    keep_arrays: bool = False,
) -> dict[str, Any]:
    # Ink is any level above zero. Pillow loads WhiteIsZero pages on the 4-bit container, so an
    # 8-level head's full ink is ~136 grey and its lightest drop ~238: anything not white prints.
    part = _gray(page) < INK_BELOW
    if not part.any():
        return {"status": "empty_layer", "message": "nothing to print on this layer"}
    scale = page_mm_per_px / photo_mm_per_px
    h = max(1, round(part.shape[0] * scale))
    w = max(1, round(part.shape[1] * scale))
    expected = cv2.resize(part.astype(np.uint8), (w, h), interpolation=cv2.INTER_AREA) > 0
    jetted = jetted_mask(post, pre)
    total_jetted = int(jetted.sum())
    exp_px = int(expected.sum())

    best = align_to_jetted(expected, jetted)
    if best is None:
        # Nothing changed/darkened anywhere. Either nothing was jetted (all nozzles blocked, job not
        # running) or this binder doesn't show under the camera; the photo can't tell which, so say
        # that rather than failing every layer (seen on every real run up to 2026-12).
        return {"status": "not_visible", "used_pre_jet": pre is not None,
                "message": "no binder visible in the photo: either nothing was jetted, or this "
                           "binder doesn't show against the powder under the current lighting"}
    else:
        printed = _unorient(_window(jetted, best["y0"], best["x0"], *best["shape"]),
                            best["k"], best["flip"])
    hit = expected & printed
    coverage = int(hit.sum()) / max(1, exp_px)
    overspray = max(0, total_jetted - int(hit.sum())) / max(1, exp_px)

    # Rows (cross-scan) in the slice frame: coverage per row and its neighbourhood.
    row_exp = expected.sum(axis=1).astype(np.float64)
    row_hit = hit.sum(axis=1).astype(np.float64)
    judged = row_exp >= MIN_ROW_PX
    row_cov = np.where(judged, row_hit / np.maximum(row_exp, 1), np.nan)
    streaks: list[dict[str, Any]] = []
    if judged.any():
        span = max(5, round(3.0 / photo_mm_per_px))  # ~3 mm neighbourhood
        filled = np.where(judged, row_cov, np.nanmedian(row_cov))
        base = np.array([np.median(filled[max(0, i - span):i + span + 1])
                         for i in range(len(filled))])
        low = judged & (base > 0.5) & (filled < STREAK_RATIO * base)
        i = 0
        while i < len(low):
            if low[i]:
                j = i
                while j + 1 < len(low) and low[j + 1]:
                    j += 1
                y0_mm, y1_mm = i * photo_mm_per_px, (j + 1) * photo_mm_per_px
                job_mm = 25.4 / dpi
                streaks.append({"y_mm": round(y0_mm, 2), "width_mm": round(y1_mm - y0_mm, 2),
                                "coverage": round(float(np.nanmean(row_cov[i:j + 1])), 3),
                                "job_px": [int(y0_mm / job_mm), int(np.ceil(y1_mm / job_mm))]})
                i = j + 1
            else:
                i += 1

    bands_out: list[dict[str, Any]] = []
    for b in swath_bands(swaths or [], dpi):
        r0 = max(0, int(round(b["y0_mm"] / photo_mm_per_px)))
        r1 = min(expected.shape[0], int(round(b["y1_mm"] / photo_mm_per_px)))
        n_exp = int(row_exp[r0:r1].sum()) if r1 > r0 else 0
        cov = round(float(row_hit[r0:r1].sum()) / n_exp, 3) if n_exp else None
        bands_out.append({**b, "expected": n_exp > 0, "coverage": cov,
                          "flag": "low" if cov is not None and cov < SWATH_LOW else None})

    if coverage >= GOOD and not streaks and overspray < OVERSPRAY_CHECK:
        verdict = "good"
    elif coverage >= CHECK:
        verdict = "check"
    else:
        verdict = "bad"
    out: dict[str, Any] = {
        "status": "ok", "verdict": verdict,
        "coverage": round(coverage, 3), "overspray": round(overspray, 3),
        "iou": round(float(best["iou"]), 3),
        "orientation": {"rot90": best["k"], "flip": best["flip"]},
        "used_pre_jet": pre is not None,
        "streaks": streaks, "swaths": bands_out,
        "mm_per_px": photo_mm_per_px,
    }
    if keep_arrays:
        out["_arrays"] = {"expected": expected, "printed": printed}
    return out


def overlay_png(result: dict[str, Any]) -> bytes:
    """The slice frame (scan left-right): grey = printed as planned, red = planned but not
    printed, blue = printed outside the part (within the aligned window)."""
    arr = result["_arrays"]
    exp, prn = arr["expected"], arr["printed"]
    img = np.full((*exp.shape, 3), 245, np.uint8)
    img[exp & prn] = (90, 90, 90)
    img[exp & ~prn] = (60, 60, 230)  # BGR red
    img[~exp & prn] = (230, 120, 40)  # BGR blue
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("could not encode overlay")
    return bytes(buf)
