"""Nozzle check: find the missing dashes in a bed photo of the printed nozzle-check ladder.

1. Where binder landed: ``pre_jet - post_jet`` (or the after photo alone), as for the print check.
2. The expected ladder (bars + dashes, at the photo's scale) is aligned over it in the 8 right-angle
   orientations; the darkening map is then turned back into the ladder's own frame (rows = nozzles,
   columns = scan).
3. For each step, the darkening is averaged across the step's dash columns into a profile along the
   nozzle axis. Each nozzle of that step should leave a peak at its row; a nozzle whose peak rises
   less than ``MISSING_RATIO`` of the way from the step's background to its typical peak is missing.

It only works when the camera separates neighbouring dashes of a step (``groups`` nozzles apart):
below ``MIN_SPACING_PX`` photo pixels it reports ``too_coarse`` rather than guessing.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

from vention_printer_interface.analysis.nozzle_ladder import ladder_levels
from vention_printer_interface.analysis.print_check import (
    _gray,
    _orient,
    _window,
    align_to_jetted,
    jetted_mask,
    to_page_frame,
)

MIN_SPACING_PX = 3.0
MISSING_RATIO = 0.4
MIN_STEP_CONTRAST = 4.0  # grey levels between a step's peaks and its background


def _darkening(post: np.ndarray, pre: np.ndarray | None) -> np.ndarray:
    after = cv2.GaussianBlur(_gray(post), (3, 3), 0)
    if pre is not None and pre.shape[:2] == post.shape[:2]:
        before = cv2.GaussianBlur(_gray(pre), (3, 3), 0)
        out: np.ndarray = np.clip(before - after, 0, None)
        return out
    alone: np.ndarray = np.clip(float(np.median(after)) - after, 0, None)
    return alone


def _refine(placement: dict[str, Any], oriented: np.ndarray, darkening: np.ndarray,
            reach: int = 3) -> dict[str, Any]:
    """Centroid matching is only good to a pixel or two; the dashes are about one pixel tall. Shift
    the placement within +-reach px to where the expected ink overlaps the most darkening."""
    best, best_score = placement, -1.0
    weight = oriented.astype(np.float32)
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            win = _window(darkening, placement["y0"] + dy, placement["x0"] + dx, *weight.shape)
            score = float((win * weight).sum())
            if score > best_score:
                best_score = score
                best = {**placement, "y0": placement["y0"] + dy, "x0": placement["x0"] + dx}
    return best


def analyze_ladder(post: np.ndarray, layout: dict[str, Any], *, photo_mm_per_px: float,
                   pre: np.ndarray | None = None) -> dict[str, Any]:
    page_mm = 25.4 / float(layout["dpi"])
    s = page_mm / photo_mm_per_px  # photo px per page px
    spacing = layout["groups"] * s
    base = {"first": layout["first"], "last": layout["last"], "groups": layout["groups"],
            "spacing_px": round(spacing, 2), "used_pre_jet": pre is not None}
    if spacing < MIN_SPACING_PX:
        return {**base, "status": "too_coarse", "resolvable": False,
                "message": f"the camera puts neighbouring dashes {spacing:.1f} px apart (needs "
                           f"{MIN_SPACING_PX:g}); print a ladder with more groups (e.g. "
                           f"{int(np.ceil(MIN_SPACING_PX / s))}) or move the camera closer"}
    page = ladder_levels(layout, 1) > 0
    h, w = max(1, round(page.shape[0] * s)), max(1, round(page.shape[1] * s))
    expected = cv2.resize(page.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA) > 0
    # Coarse placement from the bars alone: the jetted-area mask's opening erases the ~1 px dashes,
    # and the bars (full start bar, partial end bar) fix the orientation unambiguously.
    bars_page = np.zeros_like(page)
    bars_page[:, : layout["bar_px"]] = True
    bars_page[: layout["end_bar_rows"], -layout["bar_px"]:] = True
    bars = cv2.resize(bars_page.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA) > 0.5
    placement = align_to_jetted(bars, jetted_mask(post, pre))
    if placement is None:
        return {**base, "status": "not_visible", "resolvable": True,
                "message": "no binder visible in the photo (nothing jetted, or the binder doesn't "
                           "show under this lighting)"}
    darkening = _darkening(post, pre)
    placement = _refine(placement, _orient(expected, placement["k"], placement["flip"]), darkening)
    dark = to_page_frame(darkening, placement)
    bar = max(1, int(layout["bar_px"] * s))
    bar_dark = float(np.median(dark[:, :bar])) if dark.shape[1] > bar else 0.0
    missing: list[int] = []
    unreadable: list[int] = []
    checked = 0
    rows = np.arange(dark.shape[0], dtype=np.float32)
    by_step: dict[int, list[dict[str, Any]]] = {}
    for d in layout["dashes"]:
        by_step.setdefault(int(d["step"]), []).append(d)
    for step, dashes in sorted(by_step.items()):
        x0, x1 = dashes[0]["x0"] * s, dashes[0]["x1"] * s
        c0, c1 = int(np.ceil(x0 + 0.15 * (x1 - x0))), int(np.floor(x1 - 0.15 * (x1 - x0)))
        if c1 <= c0:
            c0, c1 = int(x0), int(np.ceil(x1))
        prof = dark[:, c0:c1].mean(axis=1)
        half = max(1.0, 0.3 * spacing)
        peaks = []
        for d in dashes:
            yc = (d["row"] + 0.5) * s
            near = (rows >= yc - half) & (rows <= yc + half)
            peaks.append(float(prof[near].max()) if near.any() else 0.0)
        mids = [(dashes[i]["row"] + dashes[i + 1]["row"] + 1) * s / 2
                for i in range(len(dashes) - 1)]
        gaps = [prof[min(len(prof) - 1, int(round(m)))] for m in mids]
        bg = float(np.median(gaps)) if gaps else 0.0
        ref = float(np.median(peaks))
        if ref - bg < MIN_STEP_CONTRAST:
            unreadable.append(step)
            continue
        for d, v in zip(dashes, peaks, strict=True):
            checked += 1
            if v - bg < MISSING_RATIO * (ref - bg):
                missing.append(int(d["nozzle"]))
    missing.sort()
    return {**base, "status": "ok", "resolvable": True, "checked": checked,
            "missing": missing, "meteor_list": ",".join(f"1:{n}" for n in missing),
            "unreadable_steps": unreadable, "bars_visible": bar_dark >= MIN_STEP_CONTRAST,
            "alignment_iou": round(float(placement["iou"]), 3),
            "orientation": {"rot90": placement["k"], "flip": placement["flip"]}}
