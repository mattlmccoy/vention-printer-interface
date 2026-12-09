"""Nozzle-check ladder: a one-layer test job in which every nozzle prints its own dash.

Page rows run across the head (one row = one nozzle at 720 dpi) and columns along the scan. The
nozzles are split into ``groups`` interleaved sets; step ``r`` prints a dash ``dash_mm`` long for
every nozzle with ``(nozzle - first) % groups == r``, and the steps follow one another along the
scan. Neighbouring dashes in a step are ``groups`` nozzles apart (16 x 35 um = 0.56 mm), wide enough
for the bed camera to tell them apart. A solid bar across every nozzle at the start proves the head
fired; the end bar covers only the first 40% of the nozzles, so the pattern has no mirror twin and
the photo can only be read one way round (a symmetric ladder let a flipped photo swap nozzle n for
last+first-n). A missing dash = a dead (or badly deflected) nozzle.

The page starts at nozzle ``first``: Meteor must print it with the image's Y offset at
``row_offset`` rows (``nozzle - 1`` for the first row), which the layout file records.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from vention_printer_interface.jobs.tiff_writer import write_levels_tiff

XAAR_2002_NOZZLES = 2000  # Xaar 2001+/2002: 2000 nozzles at 720 dpi (70.5 mm)


def _px(mm: float, dpi: int) -> int:
    return max(1, int(round(mm * dpi / 25.4)))


def ladder_layout(*, first: int = 1, last: int = XAAR_2002_NOZZLES, groups: int = 16,
                  dash_mm: float = 2.0, gap_mm: float = 1.0, bar_mm: float = 1.5,
                  dpi: int = 720, nozzles: int = XAAR_2002_NOZZLES) -> dict[str, Any]:
    if not 1 <= first <= last <= nozzles:
        raise ValueError(f"nozzle span must be within 1..{nozzles} (got {first}..{last})")
    if not 2 <= groups <= 64:
        raise ValueError("groups must be 2..64")
    dash, gap, bar = _px(dash_mm, dpi), _px(gap_mm, dpi), _px(bar_mm, dpi)
    dashes = []
    for n in range(first, last + 1):
        step = (n - first) % groups
        x0 = bar + gap + step * (dash + gap)
        dashes.append({"nozzle": n, "row": n - first, "step": step, "x0": x0, "x1": x0 + dash})
    width = bar + gap + groups * (dash + gap) + bar
    return {"first": first, "last": last, "groups": groups, "dpi": dpi, "dash_px": dash,
            "gap_px": gap, "bar_px": bar, "width": width, "height": last - first + 1,
            "end_bar_rows": max(1, int(np.ceil(0.4 * (last - first + 1)))),
            "row_offset": first - 1, "dashes": dashes}


def ladder_levels(layout: dict[str, Any], level: int) -> np.ndarray:
    a = np.zeros((layout["height"], layout["width"]), np.uint8)
    bar = layout["bar_px"]
    a[:, :bar] = level
    a[: layout["end_bar_rows"], -bar:] = level  # partial: breaks the mirror symmetry
    for d in layout["dashes"]:
        a[d["row"], d["x0"]:d["x1"]] = level
    return a


def write_ladder_job(root: Path, *, first: int = 1, last: int = XAAR_2002_NOZZLES,
                     groups: int = 16, dash_mm: float = 2.0, gap_mm: float = 1.0,
                     bar_mm: float = 1.5, dpi: int = 720, bpp: int = 4, grey_levels: int = 8,
                     layer_height_mm: float = 0.1) -> Path:
    """A job folder in ``root`` (the hot folder) that VPI and MetPrint treat like a slice job."""
    lay = ladder_layout(first=first, last=last, groups=groups, dash_mm=dash_mm, gap_mm=gap_mm,
                        bar_mm=bar_mm, dpi=dpi)
    name = f"NOZZLECHECK_{first}-{last}"
    d = Path(root) / f"{time.strftime('%Y%m%d_%H%M%S')}_{name}"
    d.mkdir(parents=True, exist_ok=False)
    write_levels_tiff(d / f"{name}_Page1_Clr1.tif", ladder_levels(lay, grey_levels - 1),
                      bpp=bpp, dpi=dpi)
    mm = 25.4 / dpi
    (d / "job_info.json").write_text(json.dumps({
        "generated_by": "VPI nozzle check", "job_name": name, "kind": "nozzle_check",
        "layer_count": 1, "tiff_count": 1, "dpi": dpi, "bpp": bpp, "grey_levels": grey_levels,
        "bbox_mm": {"x_mm": round(lay["width"] * mm, 3), "y_mm": round(lay["height"] * mm, 3),
                    "z_mm": layer_height_mm},
        "height_mm": layer_height_mm, "layer_height_mm": layer_height_mm, "compression": "none",
        "color_plane": 1, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, indent=2))
    (d / "nozzle_ladder.json").write_text(json.dumps(lay))
    return d
