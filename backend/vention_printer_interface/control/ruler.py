"""Placement ruler: a one-layer paper test job with numbered ticks, printed so its 0 lands where the
console thinks the cylinder's center is. The operator reads which tick sits in the middle of the
cylinder (through the paper); that tick says how far the real center is from the predicted one.

Page columns run along the scan. Value ``v`` (mm, -80..+80) sits ``ZERO_OFFSET_MM + v`` from the
first printed column. The machine prints pages reversed (upside down, seen on the first paper ruler
2026-12-15), so the drawing is stored rotated 180 deg to read right way up, and 0 sits in the exact
middle of the page so the reading means the same distance whichever way a page prints.
Ticks: 1 mm (short, at the top and bottom edges), 5 mm (longer), 10 mm (full height, so an
edge can be read wherever the cylinder is widest), numbers every 10 mm at the top, middle, bottom.
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from vention_printer_interface.jobs.tiff_writer import write_levels_tiff

SPAN_MM = 80
ZERO_OFFSET_MM = 92.0  # 12 mm margin past each end, so +80's label fits and 0 is the page middle
# along the scan, across the head (fits the 70.6 mm swath)
PAGE_MM = (2 * ZERO_OFFSET_MM, 60.0)
JOB_NAME = "PLACEMENTRULER"
KIND = "placement_ruler"
_LINE_PX = 3
_SHORT_MM, _MID_MM = 3.0, 6.0
_LABEL_MM = 4.0


def _px(mm: float, dpi: int) -> int:
    return round(mm * dpi / 25.4)


def _drawn_column(v: float, dpi: int) -> int:
    return _px(ZERO_OFFSET_MM + v, dpi)


def value_column(v: float, dpi: int = 720) -> int:
    """Value ``v``'s column in the stored (rotated) page."""
    return _px(PAGE_MM[0], dpi) - 1 - _drawn_column(v, dpi)


def ruler_levels(dpi: int = 720, ink: int = 7) -> np.ndarray:
    w, h = _px(PAGE_MM[0], dpi), _px(PAGE_MM[1], dpi)
    im = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(im)
    short, mid = _px(_SHORT_MM, dpi), _px(_MID_MM, dpi)
    half = _LINE_PX // 2
    for v in range(-SPAN_MM, SPAN_MM + 1):
        x = _drawn_column(v, dpi)
        if v % 10 == 0:
            d.rectangle((x - half, 0, x + half, h - 1), fill=255)
        else:
            n = mid if v % 5 == 0 else short
            d.rectangle((x - half, 0, x + half, n - 1), fill=255)
            d.rectangle((x - half, h - n, x + half, h - 1), fill=255)
    font = ImageFont.load_default(size=_px(_LABEL_MM, dpi))
    gap = _px(1.0, dpi)
    for v in range(-SPAN_MM, SPAN_MM + 1, 10):
        text = f"+{v}" if v > 0 else str(v)
        x = _drawn_column(v, dpi) + gap  # beside the line, so the line itself stays readable
        for y in (mid + gap, h // 2 - _px(_LABEL_MM / 2, dpi), h - mid - gap - _px(_LABEL_MM, dpi)):
            d.text((x, y), text, fill=255, font=font)
    drawn = np.where(np.asarray(im) >= 128, ink, 0).astype(np.uint8)
    return np.ascontiguousarray(np.rot90(drawn, 2))  # the machine prints pages upside down


def _clear_old_rulers(root: Path) -> None:
    """Remove earlier ruler jobs (VPI's own, marked kind=placement_ruler) from the hot folder."""
    for d in Path(root).iterdir():
        info = d / "job_info.json"
        if not (d.is_dir() and info.is_file()):
            continue
        try:
            if json.loads(info.read_text()).get("kind") == KIND:
                shutil.rmtree(d)
        except (OSError, ValueError):
            continue  # not ours to judge, or busy: leave it


def write_ruler_job(root: Path, *, dpi: int = 720, bpp: int = 4, grey_levels: int = 8) -> Path:
    """A ruler job folder in ``root`` (the hot folder), shaped like a sliced job. Each ruler gets
    its own page-file name: MetPrint's hot folder groups pages by file name and refuses to print
    when two groups share one (lab 2026-12-15), so earlier rulers are also cleared."""
    _clear_old_rulers(Path(root))
    now = datetime.now()
    name = f"{JOB_NAME}{now:%m%d%H%M%S}{now.microsecond // 1000:03d}"
    d = Path(root) / f"{now:%Y%m%d_%H%M%S}_{name}"
    d.mkdir(parents=True, exist_ok=False)
    levels = ruler_levels(dpi, grey_levels - 1)
    write_levels_tiff(d / f"{name}_Page1_Clr1.tif", levels, bpp=bpp, dpi=dpi)
    (d / "job_info.json").write_text(json.dumps({
        "generated_by": "VPI placement ruler", "job_name": name, "kind": KIND,
        "layer_count": 1, "tiff_count": 1, "dpi": dpi, "bpp": bpp, "grey_levels": grey_levels,
        "bbox_mm": {"x_mm": PAGE_MM[0], "y_mm": PAGE_MM[1], "z_mm": 0.1},
        "height_mm": 0.1, "layer_height_mm": 0.1, "compression": "none", "color_plane": 1,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, indent=2))
    (d / "ruler.json").write_text(json.dumps({
        "zero_offset_mm": ZERO_OFFSET_MM, "min": -SPAN_MM, "max": SPAN_MM, "dpi": dpi,
        "page_mm": list(PAGE_MM)}))
    return d


def ruler_image_x_true(origin_to_edge_mm: float, diameter_mm: float) -> float:
    """The Image X (true mm) that puts the ruler's 0 at the predicted cylinder center."""
    return origin_to_edge_mm + diameter_mm / 2.0 - ZERO_OFFSET_MM


def measured_part_x(diameter_mm: float, value_mm: float) -> float:
    """Where the ruler page's start landed, measured from the cylinder's leading edge (negative =
    before it), given that tick ``value_mm`` sits at the cylinder's center."""
    return diameter_mm / 2.0 - (value_mm + ZERO_OFFSET_MM)
