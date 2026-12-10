"""The saved encoder-to-gantry calibration: VPI's own record, nothing written to Meteor or
MachineMotion.

``<calibrations>/encoder.json`` holds the current one; every save is also kept in
``encoder_history.jsonl`` so a change can be traced. The live view uses the saved scale to show the
encoder in the gantry's millimetres and the drift between them; the run report compares each run
with it.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from vention_printer_interface.analysis.encoder_compare import NOMINAL_MM_PER_PX

CURRENT = "encoder.json"
HISTORY = "encoder_history.jsonl"
MAX_SCALE_PPM = 20_000.0  # a 2 % scale error is a wrong cfg or a broken reading, not a calibration


class EncoderCalibrationError(ValueError):
    pass


def calibration_from_summary(summary: dict[str, Any], *, source: str) -> dict[str, Any]:
    """The record to save, from an analysis summary. Refuses one that can't stand as a
    calibration: no fitted scale or lag, or a scale too far from nominal to be believable."""
    if not summary.get("scale_fitted"):
        raise EncoderCalibrationError(
            "the scale wasn't measured — it needs at least 50 mm of gantry travel")
    if not summary.get("lag_fitted"):
        raise EncoderCalibrationError("the lag wasn't measured — it needs the gantry moving")
    a = float(summary["mm_per_px"])
    ppm = (abs(a) / NOMINAL_MM_PER_PX - 1) * 1e6
    if not math.isfinite(ppm) or abs(ppm) > MAX_SCALE_PPM:
        raise EncoderCalibrationError(
            f"the measured scale is {ppm:+.0f} ppm from nominal — check the encoder cfg and "
            "wiring before calibrating to it")
    return {
        "mm_per_px": a, "scale_ppm": ppm, "lag_ms": float(summary["lag_ms"]),
        "backlash_mm": summary.get("backlash_mm"), "rms_mm": float(summary["rms_mm"]),
        "span_mm": float(summary.get("span_mm") or 0.0), "pairs": int(summary.get("pairs") or 0),
        "source": source, "saved_at": time.time(),
    }


def load(folder: Path) -> dict[str, Any] | None:
    p = folder / CURRENT
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("mm_per_px"), (int, float)) else None


def save(folder: Path, record: dict[str, Any]) -> dict[str, Any]:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (CURRENT + ".tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    tmp.replace(folder / CURRENT)
    with (folder / HISTORY).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"action": "save", **record}) + "\n")
    return record


def clear(folder: Path) -> None:
    p = folder / CURRENT
    if p.exists():
        p.unlink()
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / HISTORY).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"action": "clear", "at": time.time()}) + "\n")


def history(folder: Path, limit: int = 20) -> list[dict[str, Any]]:
    p = folder / HISTORY
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows[::-1]
