"""Nozzle coverage: which printhead nozzles each layer of a sliced job uses.

Meteor prints the page with its rows across the head: the page's Y axis runs along the nozzle row
("YPrintPosition: Y-position of the first nozzle in pixels, relative to the first line of the full
image"). At the head's native 720 dpi one image row is one nozzle pitch, so with the image offset
``y_offset_px`` (Meteor calibration ImagePositions Y, 0 on the lab PC as of 2026-12-09):

    nozzle (1-based, counted along the plane) = row + y_offset_px + 1
    head = (nozzle - 1) // nozzles_per_head + 1, nozzle within head = (nozzle - 1) % N + 1

The Xaar 2001+/2002 has 2000 nozzles at 720 dpi (a 70.5 mm band). Both the head count and the
mapping are taken from the datasheet / Meteor docs; the first Meteor-driven print records the real
swath positions (run/meteor/swaths_cad_*.json), which confirm or correct them.

A row "uses" a nozzle when any pixel in it carries ink (any grey level above zero). Missing nozzles
(Meteor's MissingNozzles "head:nozzle,..." list, or a what-if list) are matched against that.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from PIL import Image

from vention_printer_interface.jobs.store import JobInfo

XAAR_2002_NOZZLES = 2000
INK_BELOW = 250  # page pixels darker than this carry ink (255 = none; lightest drop ~238)


def ink_rows(gray: np.ndarray) -> np.ndarray:
    """Ink pixels per image row (int32)."""
    return (gray < INK_BELOW).sum(axis=1).astype(np.int32)


def _page_rows(path: Any) -> np.ndarray:
    with Image.open(path) as im:
        return ink_rows(np.asarray(im.convert("L")))


def to_ranges(values: Any) -> list[list[int]]:
    vals = sorted(int(v) for v in values)
    out: list[list[int]] = []
    for v in vals:
        if out and v == out[-1][1] + 1:
            out[-1][1] = v
        else:
            out.append([v, v])
    return out


def parse_missing(raw: Any, plane: str = "1") -> list[tuple[int, int]]:
    """Meteor's "head:nozzle,..." (or GetCalibration's {"plane": "list"}) -> [(head, nozzle)]."""
    if isinstance(raw, dict):
        raw = raw.get(plane) or raw.get(int(plane) if plane.isdigit() else plane) or ""
    out: list[tuple[int, int]] = []
    for tok in str(raw or "").split(","):
        h, _, n = tok.strip().partition(":")
        if h.strip().isdigit() and n.strip().isdigit() and int(h) > 0 and int(n) > 0:
            out.append((int(h), int(n)))
    return out


def image_offset_px(image_positions: Any, dpi: int) -> int:
    """Meteor ImagePositions "x_mm,y_mm" -> the image's Y offset along the head, in rows."""
    try:
        y_mm = float(str(image_positions).split(",")[1])
    except (IndexError, ValueError):
        return 0
    return int(round(y_mm * dpi / 25.4))


def job_usage(job: JobInfo, *, nozzles: int = XAAR_2002_NOZZLES, y_offset_px: int = 0,
              missing: list[tuple[int, int]] | None = None,
              keep_arrays: bool = False) -> dict[str, Any]:
    rows_by_layer = [_page_rows(p) for p in job.pages]
    height = max((len(r) for r in rows_by_layer), default=0)
    span = max(nozzles, height + y_offset_px)
    used = np.zeros((len(rows_by_layer), span), np.int32)  # layer x plane-nozzle (0-based)
    layers = []
    for i, r in enumerate(rows_by_layer):
        idx = np.nonzero(r)[0] + y_offset_px
        idx = idx[(idx >= 0) & (idx < span)]
        used[i, idx] = r[idx - y_offset_px]
        layers.append({
            "layer": i + 1,
            "first_nozzle": int(idx.min()) + 1 if idx.size else None,
            "last_nozzle": int(idx.max()) + 1 if idx.size else None,
            "nozzles_used": int(idx.size),
            "ink_px": int(r.sum()),
        })
    any_used = (used > 0).any(axis=0)
    last = int(np.nonzero(any_used)[0].max()) + 1 if any_used.any() else 0
    first = int(np.nonzero(any_used)[0].min()) + 1 if any_used.any() else 0
    per_nozzle_layers = (used > 0).sum(axis=0)
    miss_out = []
    for head, n in sorted(set(missing or [])):
        k = (head - 1) * nozzles + n - 1  # 0-based plane nozzle
        col = used[:, k] if 0 <= k < span else np.zeros(len(rows_by_layer), np.int32)
        hit = np.nonzero(col)[0] + 1
        miss_out.append({"head": head, "nozzle": n, "plane_nozzle": k + 1,
                         "hits_part": bool(hit.size), "layers": to_ranges(hit.tolist()),
                         "ink_px": int(col.sum())})
    out: dict[str, Any] = {
        "job": job.name, "folder": job.dir.name, "dpi": job.dpi,
        "nozzles_per_head": nozzles, "y_offset_px": y_offset_px,
        "layer_count": len(rows_by_layer),
        "used_span": [first, last] if last else None,
        "swaths_needed": max(1, -(-last // nozzles)) if last else 0,
        "beyond_one_swath": last > nozzles,
        "layers": layers,
        "per_nozzle_layers": per_nozzle_layers[:max(nozzles, last)].tolist(),
        "missing": miss_out,
    }
    if keep_arrays:
        out["_used"] = used
    return out


def usage_map_png(usage: dict[str, Any], max_w: int = 1000) -> bytes:
    """Layers (top = layer 1) x nozzles, cropped to the used span: ink in grey (darker = more
    ink), missing nozzles as red columns (bright red where they hit the part)."""
    used: np.ndarray = usage["_used"]
    span = usage.get("used_span") or [1, used.shape[1]]
    lo, hi = max(0, span[0] - 1 - 20), min(used.shape[1], span[1] + 20)
    crop = used[:, lo:hi].astype(np.float32)
    peak = float(crop.max()) or 1.0
    grey = (245 - 200 * (crop / peak)).astype(np.uint8)
    img = cv2.cvtColor(grey, cv2.COLOR_GRAY2BGR)
    for m in usage.get("missing", []):
        k = int(m["plane_nozzle"]) - 1 - lo
        if 0 <= k < img.shape[1]:
            col = crop[:, k] > 0
            img[:, k] = (190, 190, 255)
            img[col, k] = (40, 40, 220)
    scale_x = max(1, max_w // max(1, img.shape[1]))
    scale_y = max(1, min(6, 600 // max(1, img.shape[0])))
    img = cv2.resize(img, (img.shape[1] * scale_x, img.shape[0] * scale_y),
                     interpolation=cv2.INTER_NEAREST)
    if img.shape[1] > max_w:
        img = cv2.resize(img, (max_w, img.shape[0]), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("could not encode the usage map")
    return bytes(buf)
