"""Did the science camera hold still? Checks each stored still against the print's first one.

A real print (126 stills, camera left on auto) turned pink, orange and purple for 34 layers with no
record of why. The browser now locks the camera and sends what it read back
(``parse_camera_report``), but a camera can misreport itself, so the image is checked too: overall
color and powder brightness against the first still of the print. Thresholds were set on that print:
neutral stills stay within 8.5 % of the first one's red/blue ratio, the mildest cast is 14 % off.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

import numpy as np

from vention_printer_interface.vision.store import read_manifest

log = logging.getLogger(__name__)

COLOR_DRIFT_LN = 0.10  # change of any channel ratio vs the first still
COLOR_CAST_LN = 0.20  # no reference: powder is near-neutral, so this far from gray is a cast
BRIGHTNESS_DRIFT = 0.20  # change of the powder level vs the first still
MAX_REPORT_CHARS = 8000
LOCKED_CONTROLS = {"exposure": "exposure", "white_balance": "white balance", "focus": "focus"}
STATUSES = ("locked", "refused", "unknown", "unsupported")

Warnings = list[dict[str, str]]


def _warn(code: str, text: str) -> dict[str, str]:
    return {"code": code, "text": text}


def still_color(image_bgr: Any) -> dict[str, Any]:
    """Mean color and powder level (90th-percentile gray) of an OpenCV (BGR) still."""
    px = np.asarray(image_bgr)[::8, ::8, :3].astype(float)
    b, g, r = px.reshape(-1, 3).mean(axis=0)
    return {"mean_rgb": [round(float(v), 1) for v in (r, g, b)],
            "powder_level": round(float(np.percentile(px.mean(axis=2), 90)), 1)}


def _log_ratios(color: dict[str, Any]) -> list[float]:
    r, g, b = (max(float(v), 1.0) for v in color["mean_rgb"])
    return [math.log(r / b), math.log(r / g), math.log(b / g)]


def color_warnings(color: dict[str, Any], reference: dict[str, Any] | None) -> Warnings:
    now = _log_ratios(color)
    if reference is None:
        if max(abs(v) for v in now) > COLOR_CAST_LN:
            return [_warn("color_cast", "the photo has a strong color cast")]
        return []
    out: Warnings = []
    if max(abs(a - b) for a, b in zip(now, _log_ratios(reference), strict=True)) > COLOR_DRIFT_LN:
        out.append(_warn("color_drift", "the photo's color changed since this print's first photo"))
    was = max(float(reference["powder_level"]), 1.0)
    change = float(color["powder_level"]) / was - 1.0
    if abs(change) > BRIGHTNESS_DRIFT:
        out.append(_warn("brightness_drift",
                         f"the photo is {abs(change):.0%} {'brighter' if change > 0 else 'darker'} "
                         "than this print's first photo"))
    return out


def _num(v: Any) -> float | None:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return v if ok else None


def _text(v: Any) -> str | None:
    return v[:200] if isinstance(v, str) else None


def _is_auto(mode: Any) -> bool | None:
    """None (unknown) when the browser didn't report the mode; never assumed manual."""
    return None if not isinstance(mode, str) else mode not in ("manual", "none")


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def parse_camera_report(raw: str | None) -> dict[str, Any] | None:
    """The browser's camera report (JSON) as sidecar fields, or None when there is no usable one.
    Never raises: a bad report must not cost the photo. Exposure is in the browser's own unit
    (100 us). The browser can't read analog gain, so ``gain`` stays None (unknown)."""
    if not raw or len(raw) > MAX_REPORT_CHARS:
        return None
    try:
        rep = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(rep, dict):
        return None
    s, req = _dict(rep.get("settings")), _dict(rep.get("requested"))
    lock = {}
    for key in LOCKED_CONTROLS:
        item = _dict(_dict(rep.get("lock")).get(key))
        status = item.get("status")
        lock[key] = {"target": _num(item.get("target")), "actual": _num(item.get("actual")),
                     "status": status if status in STATUSES else "unknown",
                     "note": _text(item.get("note"))}
    return {
        "model": _text(rep.get("label")),
        "device_id": _text(rep.get("device_id")),
        "requested": {k: _num(req.get(k)) for k in ("width", "height")} if req else None,
        "controls": {
            "exposure": _num(s.get("exposureTime")),
            "gain": None,
            "white_balance": _num(s.get("colorTemperature")),
            "focus": _num(s.get("focusDistance")),
            "auto_exposure": _is_auto(s.get("exposureMode")),
            "auto_white_balance": _is_auto(s.get("whiteBalanceMode")),
            "auto_focus": _is_auto(s.get("focusMode")),
            **{k: _num(s.get(k)) for k in ("brightness", "contrast", "saturation", "sharpness")},
        },
        "lock": lock,
    }


def lock_warnings(report: dict[str, Any] | None) -> Warnings:
    if report is None:
        return [_warn("no_camera_values",
                      "no camera values came with the photo, so the lock is unverified")]
    out: Warnings = []
    for key, name in LOCKED_CONTROLS.items():
        item = report["lock"][key]
        status = item["status"]
        if status == "locked" or (key == "focus" and status != "refused"):
            continue  # an unreadable focus is saved as unknown; the lens is set by hand
        why = {"refused": "the camera did not hold the locked value",
               "unsupported": "this camera or browser can't lock it",
               "unknown": "the camera won't say what it is set to"}[status]
        note = f" ({item['note']})" if item.get("note") else ""
        out.append(_warn(f"{key}_{status}", f"{name}: {why}{note}"))
    return out


def _reference(run_dir: Path, stage: str) -> dict[str, Any] | None:
    """Color of the print's first still of this stage, with its layer number."""
    for rec in read_manifest(run_dir):
        if rec.get("stage") != stage:
            continue
        side = run_dir / "vision" / f"layer_{int(rec['layer']):04d}" / f"{stage}.json"
        try:
            color = json.loads(side.read_text(encoding="utf-8")).get("color")
        except (OSError, ValueError) as exc:
            log.warning("can't read the reference still %s (%s)", side, exc)
            return None
        return {**color, "layer": rec["layer"]} if color else None
    return None


def review_still(image_bgr: Any, report: dict[str, Any] | None, run_dir: Path,
                 stage: str) -> dict[str, Any]:
    """Sidecar fields for one still: camera values, lock outcome, measured color, warnings."""
    color = still_color(image_bgr)
    ref = _reference(run_dir, stage)
    out: dict[str, Any] = {
        "color": {**color, "reference_layer": ref["layer"] if ref else None},
        "warnings": lock_warnings(report) + color_warnings(color, ref),
    }
    if report is not None:
        out.update({k: report[k] for k in ("controls", "lock", "model", "device_id", "requested")})
    return out


__all__ = ["color_warnings", "lock_warnings", "parse_camera_report", "review_still", "still_color"]
