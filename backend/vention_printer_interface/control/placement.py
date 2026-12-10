"""Where each job's image lands in the build cylinder, from measured machine geometry.

Meteor starts a page a set distance after its product-detect (PD) sensor fires: the **Image X
position** (``ImagePositions``, mm, Setup › General › X/Y Axis), counted on the encoder. Parts sit
in different places in the cylinder from job to job, so that distance used to be retyped per print.
Here it is computed instead:

    Image X (true mm) = pd_to_edge_mm + part_x_mm

* ``pd_to_edge_mm`` — a machine constant: how far the gantry travels from the moment the PD sensor
  fires until the nozzle line is over the cylinder's leading edge. Measured once (see the
  ``from_*`` helpers) and saved by VPI.
* ``part_x_mm`` — per job: from the cylinder's leading edge to the part's leading edge (the sliced
  page starts at the part, so this is where its image starts). Defaults to centred.

Meteor turns Image X into encoder pixels at a nominal 720 dpi. When the encoder calibration shows a
pixel covers ``scale_ppm`` more real travel than nominal, the value sent is scaled down to match,
so the real distance is right.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

DEFAULT_CYLINDER_DIAMETER_MM = 99.2  # the build cylinder bore (see vision/board_gen.py)
VERIFY_TOL_MM = 0.01  # Meteor stores Image X to 0.01 mm
MIN_RUNUP_MM = 0.0
GEOMETRY_FILE = "bed_geometry.json"
PLACEMENT_FILE = "placement.json"
HISTORY_FILE = "bed_geometry_history.jsonl"


class PlacementError(ValueError):
    pass


# ---------------------------------------------------------------------------------- geometry math
def default_part_x(diameter_mm: float, bbox_x_mm: float) -> float:
    """The part centred along the scan: its leading edge this far inside the cylinder's."""
    return (diameter_mm - bbox_x_mm) / 2.0


def fit_problems(diameter_mm: float, bbox_x_mm: float, bbox_y_mm: float, part_x_mm: float
                 ) -> list[str]:
    """Why a part of this footprint, with its leading edge ``part_x_mm`` into the cylinder (and
    centred across it), wouldn't fit inside the round bore. Empty when it fits."""
    r = diameter_mm / 2.0
    problems: list[str] = []
    if part_x_mm < 0:
        problems.append(f"the part starts {-part_x_mm:.1f} mm before the cylinder's leading edge")
    far = part_x_mm + bbox_x_mm
    if far > diameter_mm:
        problems.append(f"the part ends {far - diameter_mm:.1f} mm past the cylinder's far edge")
    if not problems:
        hy = bbox_y_mm / 2.0
        worst = max(math.hypot(x - r, hy) for x in (part_x_mm, far))
        if worst > r + 1e-9:
            problems.append(f"a corner of the part is {worst - r:.1f} mm outside the round bore "
                            f"({diameter_mm:.1f} mm) — move it toward the centre")
    return problems


def image_x(pd_to_edge_mm: float, part_x_mm: float, scale_ppm: float = 0.0) -> dict[str, float]:
    """The Image X to give Meteor: the true distance from the PD trigger to the image start, and
    the value Meteor needs (in its nominal-720-dpi millimetres) to travel that far."""
    true_mm = pd_to_edge_mm + part_x_mm
    meteor_mm = true_mm / (1.0 + scale_ppm * 1e-6)
    return {"true_mm": true_mm, "meteor_mm": meteor_mm, "scale_ppm": scale_ppm}


def from_reference(image_x_mm: float, measured_part_x_mm: float, scale_ppm: float = 0.0) -> float:
    """pd_to_edge from a print you already have: with Meteor's Image X at ``image_x_mm``, the
    image's leading edge landed ``measured_part_x_mm`` inside the cylinder's leading edge."""
    return image_x_mm * (1.0 + scale_ppm * 1e-6) - measured_part_x_mm


def from_test(pd_to_edge_mm: float, commanded_part_x_mm: float, measured_part_x_mm: float) -> float:
    """Correct pd_to_edge after a test print: it was meant to start ``commanded`` mm in and started
    ``measured`` mm in, so the edge is ``commanded - measured`` further from the PD than thought."""
    return pd_to_edge_mm + (commanded_part_x_mm - measured_part_x_mm)


def from_jog(edge_gantry_mm: float, pd_gantry_mm: float) -> float:
    """pd_to_edge from positions: the gantry position with the nozzle line over the cylinder's
    leading edge, minus the gantry position where the PD sensor fires (measured from a run)."""
    d = edge_gantry_mm - pd_gantry_mm
    if d <= 0:
        raise PlacementError(
            f"the edge ({edge_gantry_mm:.2f} mm) must be past the PD sensor "
            f"({pd_gantry_mm:.2f} mm) in the print direction")
    return d


def parse_image_positions(value: Any) -> tuple[float, str]:
    """Meteor's ``ImagePositions`` "X,Y" -> (X mm, the Y part as Meteor wrote it)."""
    s = str(value or "").strip()
    x_s, _, y_s = s.partition(",")
    try:
        x = float(x_s)
    except ValueError as exc:
        raise PlacementError(f"can't read Meteor's ImagePositions {s!r}") from exc
    return x, (y_s.strip() or "0")


def format_image_positions(x_mm: float, y: str) -> str:
    return f"{x_mm:.2f},{y}"


# ---------------------------------------------------------------------------------- stores
def _read(p: Path) -> dict[str, Any] | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _write(p: Path, data: dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(p)


def load_geometry(folder: Path) -> dict[str, Any]:
    """{pd_to_edge_mm | None, cylinder_diameter_mm, pd_gantry_mm | None, source, saved_at}."""
    d = _read(folder / GEOMETRY_FILE) or {}
    return {
        "pd_to_edge_mm": d.get("pd_to_edge_mm") if isinstance(d.get("pd_to_edge_mm"), (int, float))
        else None,
        "cylinder_diameter_mm": float(d.get("cylinder_diameter_mm") or
                                      DEFAULT_CYLINDER_DIAMETER_MM),
        "pd_gantry_mm": d.get("pd_gantry_mm") if isinstance(d.get("pd_gantry_mm"), (int, float))
        else None,
        "pd_gantry_source": d.get("pd_gantry_source"),
        "source": d.get("source"), "saved_at": d.get("saved_at"),
    }


def save_geometry(folder: Path, **changes: Any) -> dict[str, Any]:
    cur = load_geometry(folder)
    cur.update({k: v for k, v in changes.items()})
    cur["saved_at"] = time.time()
    _write(folder / GEOMETRY_FILE, cur)
    with (folder / HISTORY_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"changes": changes, "result": cur}) + "\n")
    return cur


def geometry_history(folder: Path, limit: int = 20) -> list[dict[str, Any]]:
    p = folder / HISTORY_FILE
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out[::-1]


def load_placement(folder: Path) -> dict[str, Any]:
    """{auto: bool, jobs: {job folder: part_x_mm}}. auto = set Meteor's Image X at print start."""
    d = _read(folder / PLACEMENT_FILE) or {}
    raw = d.get("jobs")
    jobs: dict[str, Any] = raw if isinstance(raw, dict) else {}
    return {"auto": bool(d.get("auto", False)),
            "jobs": {str(k): float(v) for k, v in jobs.items() if isinstance(v, (int, float))}}


def save_placement(folder: Path, data: dict[str, Any]) -> dict[str, Any]:
    _write(folder / PLACEMENT_FILE, data)
    return data


# ---------------------------------------------------------------------------------- the plan
def plan_for_job(geometry: dict[str, Any], placement: dict[str, Any], *, job_folder: str | None,
                 bbox_x_mm: float | None, bbox_y_mm: float | None, scale_ppm: float
                 ) -> dict[str, Any]:
    """Everything the UI and print start need for one job: its part position, whether it fits,
    and the Image X to send — or why it can't be computed yet."""
    dia = float(geometry["cylinder_diameter_mm"])
    out: dict[str, Any] = {"job": job_folder, "cylinder_diameter_mm": dia, "bbox_x_mm": bbox_x_mm,
                           "bbox_y_mm": bbox_y_mm, "scale_ppm": scale_ppm, "problems": []}
    if job_folder is None:
        out["problems"].append("no job selected")
        return out
    if not bbox_x_mm or bbox_x_mm <= 0:
        out["problems"].append("the job doesn't say how long the part is (no bbox in job_info)")
        return out
    default = default_part_x(dia, bbox_x_mm)
    saved = placement["jobs"].get(job_folder)
    part_x = saved if saved is not None else default
    out.update(default_part_x_mm=default, part_x_mm=part_x, centred=saved is None)
    out["fit_problems"] = fit_problems(dia, bbox_x_mm, bbox_y_mm or 0.0, part_x)
    if geometry.get("pd_to_edge_mm") is None:
        out["problems"].append("the PD-to-cylinder-edge distance isn't measured yet")
        return out
    out["image_x"] = image_x(float(geometry["pd_to_edge_mm"]), part_x, scale_ppm)
    return out
