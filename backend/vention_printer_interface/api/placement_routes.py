"""Image placement routes: where each job prints in the build cylinder, and setting Meteor's Image X
to put it there.

GET  /api/placement             geometry, the selected job's placement, Meteor's current Image X
PUT  /api/placement/job         the selected job's part position (null = centered)
PUT  /api/placement/settings    automatic placement on/off, cylinder diameter
POST /api/placement/geometry    measure the PD-to-cylinder-edge distance (4 methods)
POST /api/placement/pd          take the PD sensor position from a run's encoder record
POST /api/placement/apply       set Meteor's Image X for the selected job now
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from vention_printer_interface.control import placement as pl
from vention_printer_interface.control.print_settings import pd_park_position
from vention_printer_interface.meteor_remote import MeteorError

PRINTHEAD = 3


class PlacementJobBody(BaseModel):
    part_x_mm: float | None = Field(default=None, ge=-50, le=500)  # None -> centered


class PlacementSettingsBody(BaseModel):
    auto: bool | None = None
    cylinder_diameter_mm: float | None = Field(default=None, gt=10, le=1000)


class GeometryBody(BaseModel):
    method: Literal["manual", "reference", "test", "jog"]
    pd_to_edge_mm: float | None = Field(default=None, gt=0, le=2000)  # manual, PD sensor
    edge_gantry_mm: float | None = Field(default=None, ge=-50, le=2000)  # manual, software PD
    image_x_mm: float | None = Field(default=None, gt=0, le=2000)  # reference (None: Meteor's now)
    measured_part_x_mm: float | None = Field(default=None, ge=-100, le=500)  # reference, test
    commanded_part_x_mm: float | None = Field(default=None, ge=-100, le=500)  # test


class PdFromRunBody(BaseModel):
    run: str


def page_footprint_mm(job: Any) -> tuple[float | None, float | None]:
    """The printed page's size (along the scan, across it) in mm — what Meteor actually prints.
    From the first page's TIFF header; ``bbox_mm`` from job_info when the page can't be read."""
    dpi = float(getattr(job, "dpi", 0) or 720)
    try:
        from PIL import Image

        pages = list(getattr(job, "pages", []) or [])
        if pages:
            with Image.open(pages[0]) as im:
                w, h = im.size
            return w * 25.4 / dpi, h * 25.4 / dpi
    except Exception:  # noqa: BLE001 - fall back to the slicer's bbox
        pass
    bx, by = (getattr(job, "bbox_mm", None) or (0.0, 0.0, 0.0))[:2]
    return (float(bx) or None), (float(by) or None)


def build_placement_router(
    *,
    folder_fn: Callable[[], Path],
    job_fn: Callable[[], Any],
    meteor_fn: Callable[[], Any],
    scale_ppm_fn: Callable[[], float],
    snapshot_fn: Callable[[], dict[str, Any]],
    printing_fn: Callable[[], bool],
    plan_fn: Callable[[], Any],
    run_report_fn: Callable[[str], dict[str, Any]],
    event_fn: Callable[[str, dict[str, Any]], None],
) -> tuple[APIRouter, Callable[[], dict[str, Any] | None]]:
    """The router, and ``apply_for_print()`` for print start: sets Meteor's Image X for the
    selected job when automatic placement is on (raises HTTPException 409 if it can't), returns
    what it did (None when off or no job)."""
    r = APIRouter(prefix="/api/placement")

    def trigger() -> dict[str, Any]:
        plan = plan_fn()
        return pl.trigger_mode(bool(plan.meteor_control), str(plan.meteor_trigger),
                               float(pd_park_position(plan)))

    def job_plan() -> dict[str, Any]:
        job = job_fn()
        bx, by = page_footprint_mm(job) if job is not None else (None, None)
        plan = plan_fn()
        return pl.plan_for_job(
            pl.load_geometry(folder_fn()), pl.load_placement(folder_fn()),
            job_folder=job.dir.name if job is not None else None, bbox_x_mm=bx, bbox_y_mm=by,
            scale_ppm=scale_ppm_fn(), trigger=trigger(),
            speed_mm_s=float(plan.printing.printhead_speed),
            accel_mm_s2=float(plan.printing.printhead_accel))

    def meteor_image_x() -> dict[str, Any]:
        svc = meteor_fn()
        if svc is None:
            return {"error": "Meteor isn't enabled on this operator"}
        try:
            svc.ensure_connected()
            x, y = pl.parse_image_positions(svc.client.get_calibration().get("ImagePositions"))
            return {"x_mm": x, "y": y}
        except (MeteorError, OSError, TimeoutError, pl.PlacementError) as exc:
            return {"error": str(exc)}

    def set_image_x(x_mm: float) -> dict[str, Any]:
        """Set Meteor's Image X (keeping its Y) and read it back."""
        svc = meteor_fn()
        if svc is None:
            raise pl.PlacementError("Meteor isn't enabled on this operator")
        try:
            svc.ensure_connected()
            before, y = pl.parse_image_positions(
                svc.client.get_calibration().get("ImagePositions"))
            svc.client.update_calibration(ImagePositions=pl.format_image_positions(x_mm, y))
            after, _ = pl.parse_image_positions(
                svc.client.get_calibration().get("ImagePositions"))
        except MeteorError as exc:
            hint = (" (is Meteor's Setup window open?)" if "Unavailable" in str(exc) else "")
            raise pl.PlacementError(f"Meteor refused the Image X: {exc}{hint}") from exc
        except (OSError, TimeoutError) as exc:
            raise pl.PlacementError(f"Meteor unreachable: {exc}") from exc
        if abs(after - round(x_mm, 2)) > pl.VERIFY_TOL_MM + 1e-9:
            raise pl.PlacementError(
                f"Meteor reports Image X {after:.2f} mm after VPI set {x_mm:.2f} mm")
        return {"before_mm": before, "after_mm": after, "y": y}

    def apply(reason: str) -> dict[str, Any]:
        p = job_plan()
        if p["problems"]:
            raise pl.PlacementError("; ".join(p["problems"]))
        if p.get("fit_problems"):
            raise pl.PlacementError("the part doesn't fit where it's placed: "
                                    + "; ".join(p["fit_problems"]))
        res = set_image_x(p["image_x"]["meteor_mm"])
        out = {"job": p["job"], "part_x_mm": p["part_x_mm"], "centred": p["centred"],
               "image_x": p["image_x"], **res, "reason": reason}
        event_fn("image_x_set", {k: out[k] for k in ("job", "part_x_mm", "before_mm",
                                                       "after_mm", "reason")})
        return out

    @r.get("")
    def get_placement() -> dict[str, Any]:
        folder = folder_fn()
        plc = pl.load_placement(folder)
        return {"geometry": pl.resolve(pl.load_geometry(folder)),
                "history": pl.geometry_history(folder, 8), "trigger": trigger(),
                "auto": plc["auto"], "plan": job_plan(), "meteor": meteor_image_x(),
                "scale_ppm": scale_ppm_fn()}

    @r.put("/job")
    def put_job(body: PlacementJobBody) -> dict[str, Any]:
        job = job_fn()
        if job is None:
            raise HTTPException(409, "select a job first")
        if printing_fn():
            raise HTTPException(409, "a print is running — change the placement after it")
        folder = folder_fn()
        plc = pl.load_placement(folder)
        if body.part_x_mm is None:
            plc["jobs"].pop(job.dir.name, None)
        else:
            plc["jobs"][job.dir.name] = float(body.part_x_mm)
        pl.save_placement(folder, plc)
        event_fn("placement_job", {"job": job.dir.name, "part_x_mm": body.part_x_mm})
        return get_placement()

    @r.put("/settings")
    def put_settings(body: PlacementSettingsBody) -> dict[str, Any]:
        folder = folder_fn()
        if body.auto is not None:
            plc = pl.load_placement(folder)
            if body.auto and pl.load_geometry(folder)["pd_to_edge_mm"] is None:
                raise HTTPException(409, "measure the PD-to-cylinder-edge distance first")
            plc["auto"] = body.auto
            pl.save_placement(folder, plc)
        if body.cylinder_diameter_mm is not None:
            pl.save_geometry(folder, cylinder_diameter_mm=float(body.cylinder_diameter_mm))
        event_fn("placement_settings", body.model_dump(exclude_none=True))
        return get_placement()

    @r.post("/geometry")
    def post_geometry(body: GeometryBody) -> dict[str, Any]:
        """Measure the PD-to-cylinder-edge distance:
        manual    — type it in;
        reference — from a print you have: Meteor's Image X then (default: now) and how far
                    inside the cylinder the image's leading edge landed;
        test      — correct the saved value after a test print: where it should have started and
                    where it did;
        jog       — the nozzle line is over the cylinder's leading edge right now; with the PD
                    sensor's gantry position (from a run), the distance follows."""
        folder = folder_fn()
        geo = pl.resolve(pl.load_geometry(folder))
        scale = scale_ppm_fn()
        trig = trigger()
        soft = trig["mode"] == "software"
        key = "edge_gantry_mm" if soft else "pd_to_edge_mm"
        try:
            if body.method == "jog":
                # Both modes: the gantry position now IS the edge (nozzle line over it).
                tel = snapshot_fn().get("telemetry") or {}
                if (tel.get("referenced") or {}).get(str(PRINTHEAD)) is not True:
                    raise pl.PlacementError("the printhead gantry isn't referenced — home it")
                if (tel.get("motion_complete") or {}).get(str(PRINTHEAD)) is False:
                    raise pl.PlacementError("the printhead gantry is moving")
                edge = float((tel.get("positions") or {})[str(PRINTHEAD)])
                key, value = "edge_gantry_mm", edge
                src = f"jog: nozzle line over the edge at {edge:.2f} mm"
            elif body.method == "manual":
                v = body.edge_gantry_mm if soft else body.pd_to_edge_mm
                if v is None:
                    raise pl.PlacementError(f"{key} is required")
                value, src = float(v), "typed in"
            elif body.method == "reference":
                if body.measured_part_x_mm is None:
                    raise pl.PlacementError("measured_part_x_mm is required")
                ix = body.image_x_mm
                if ix is None:
                    m = meteor_image_x()
                    if "error" in m:
                        raise pl.PlacementError(f"can't read Meteor's Image X: {m['error']}")
                    ix = float(m["x_mm"])
                if soft:
                    value = pl.edge_from_reference(float(trig["park_mm"]), ix,
                                                   body.measured_part_x_mm, scale)
                else:
                    value = pl.from_reference(ix, body.measured_part_x_mm, scale)
                src = (f"reference ({trig['mode']} PD): Image X {ix:.2f} mm put the image "
                       f"{body.measured_part_x_mm:.2f} mm inside")
            else:
                cur = geo.get(key)
                if cur is None:
                    raise pl.PlacementError("there's no saved value to correct yet")
                if body.commanded_part_x_mm is None or body.measured_part_x_mm is None:
                    raise pl.PlacementError("commanded and measured part positions are required")
                value = pl.from_test(float(cur), body.commanded_part_x_mm,
                                     body.measured_part_x_mm)
                src = (f"test print: meant {body.commanded_part_x_mm:.2f} mm in, landed "
                       f"{body.measured_part_x_mm:.2f} mm")
        except pl.PlacementError as exc:
            raise HTTPException(409, str(exc)) from exc
        if key == "pd_to_edge_mm" and not 0 < value < 2000:
            raise HTTPException(409, f"that gives {value:.2f} mm, which can't be right — check "
                                     "the numbers")
        changes: dict[str, Any] = {key: round(value, 3), "source": src}
        # the other value is re-derived from this one (and the PD position) from now on
        other = "pd_to_edge_mm" if key == "edge_gantry_mm" else "edge_gantry_mm"
        changes[other] = None
        pl.save_geometry(folder, **changes)
        event_fn("placement_geometry", {key: round(value, 3), "source": src})
        return get_placement()

    @r.post("/pd")
    def post_pd(body: PdFromRunBody) -> dict[str, Any]:
        rep = run_report_fn(body.run)
        fwd = (rep.get("pd") or {}).get("forward")
        if not fwd:
            raise HTTPException(409, "no product detects recorded in that run")
        pos = float(fwd["position_mm"])
        pl.save_geometry(folder_fn(), pd_gantry_mm=round(pos, 3),
                         pd_gantry_source=f"run {body.run}: {fwd['n']} detects, "
                                          f"± {fwd.get('uncertainty_mm') or 0:.3f} mm")
        event_fn("placement_pd", {"run": body.run, "pd_gantry_mm": round(pos, 3)})
        return get_placement()

    @r.post("/apply")
    def post_apply() -> dict[str, Any]:
        if printing_fn():
            raise HTTPException(409, "a print is running")
        try:
            res = apply("manual")
        except pl.PlacementError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {**get_placement(), "applied": res}

    def apply_for_print() -> dict[str, Any] | None:
        if not pl.load_placement(folder_fn())["auto"] or job_fn() is None:
            return None
        try:
            return apply("print start")
        except pl.PlacementError as exc:
            raise HTTPException(
                409, f"automatic placement couldn't set Meteor's Image X: {exc}. Fix it, or turn "
                     "automatic placement off to print with Meteor's current value.") from exc

    return r, apply_for_print
