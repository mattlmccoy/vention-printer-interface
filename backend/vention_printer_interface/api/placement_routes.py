"""Image placement routes: where each job prints in the build cylinder, and setting Meteor's Image X
to put it there.

GET  /api/placement             geometry, the selected job's placement, Meteor's current Image X
PUT  /api/placement/job         the selected job's part position (null = centered)
PUT  /api/placement/settings    automatic placement on/off, cylinder diameter
POST /api/placement/geometry    measure the PD-to-cylinder-edge distance (4 methods)
POST /api/placement/pd          take the PD sensor position from a run's encoder record
POST /api/placement/apply       set Meteor's Image X for the selected job now
POST /api/placement/ruler/print  print the placement ruler on paper (one paper-mode pass)
POST /api/placement/ruler/finish save the tick at the cylinder's center (or cancel); restore

Geometry is per bed layout (``PrintSettings.bed_layout``, "standard" | "flipped").
"""

from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from vention_printer_interface.control import placement as pl
from vention_printer_interface.control import ruler
from vention_printer_interface.control.print_settings import pd_park_position
from vention_printer_interface.jobs.store import load_job
from vention_printer_interface.meteor_remote import MeteorError

PRINTHEAD = 3
RULER_FILE = "ruler_pending.json"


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


class RulerFinishBody(BaseModel):
    value_mm: float | None = Field(default=None, ge=-100, le=100)  # None -> cancel
    picks: str = Field(default="", max_length=200)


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
    layout_fn: Callable[[], str],
    jobs_root_fn: Callable[[], Path | None],
    select_job_fn: Callable[[Any], None],
    start_print_fn: Callable[[Any, dict[str, Any]], Any],
) -> tuple[APIRouter, Callable[[], dict[str, Any] | None]]:
    """The router, and ``apply_for_print()`` for print start: sets Meteor's Image X for the
    selected job when automatic placement is on (raises HTTPException 409 if it can't), returns
    what it did (None when off or no job)."""
    r = APIRouter(prefix="/api/placement")
    # The job selected before the ruler (restored after it); the path in the pending file covers
    # an operator restart in between.
    held: dict[str, Any] = {"prev_job": None}

    def geometry(layout: str | None = None) -> dict[str, Any]:
        return pl.load_geometry(folder_fn(), layout or layout_fn())

    def trigger() -> dict[str, Any]:
        plan = plan_fn()
        return pl.trigger_mode(bool(plan.meteor_control), str(plan.meteor_trigger),
                               float(pd_park_position(plan)))

    def job_plan() -> dict[str, Any]:
        job = job_fn()
        bx, by = page_footprint_mm(job) if job is not None else (None, None)
        plan = plan_fn()
        return pl.plan_for_job(
            geometry(), pl.load_placement(folder_fn()),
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

    def calibrated(g: dict[str, Any], trig: dict[str, Any]) -> bool:
        g = pl.resolve(g)
        key = "edge_gantry_mm" if trig["mode"] == "software" else "pd_to_edge_mm"
        return g.get(key) is not None

    def use_calibration() -> None:
        """A just-saved calibration is put to use: set Meteor's Image X from it at print start
        (else Print keeps saying Meteor's value differs). The operator can still turn it off."""
        plc = pl.load_placement(folder_fn())
        if not plc["auto"]:
            plc["auto"] = True
            pl.save_placement(folder_fn(), plc)

    def pending_ruler() -> dict[str, Any] | None:
        p = folder_fn() / RULER_FILE
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    @r.get("")
    def get_placement() -> dict[str, Any]:
        folder = folder_fn()
        plc = pl.load_placement(folder)
        layout, trig = layout_fn(), trigger()
        layouts = {}
        for lay in pl.LAYOUTS:
            g = geometry(lay)
            layouts[lay] = {"calibrated": calibrated(g, trig), "source": g.get("source"),
                            "saved_at": g.get("saved_at")}
        return {"geometry": pl.resolve(geometry()), "layout": layout, "layouts": layouts,
                "history": pl.geometry_history(folder, 8, layout), "trigger": trig,
                "auto": plc["auto"], "plan": job_plan(), "meteor": meteor_image_x(),
                "scale_ppm": scale_ppm_fn(), "ruler": pending_ruler()}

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
            if body.auto and geometry()["pd_to_edge_mm"] is None:
                raise HTTPException(409, "measure the PD-to-cylinder-edge distance first")
            plc["auto"] = body.auto
            pl.save_placement(folder, plc)
        if body.cylinder_diameter_mm is not None:
            pl.save_geometry(folder, layout=layout_fn(),
                             cylinder_diameter_mm=float(body.cylinder_diameter_mm))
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
        geo = pl.resolve(geometry())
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
        pl.save_geometry(folder, layout=layout_fn(), **changes)
        event_fn("placement_geometry", {key: round(value, 3), "source": src})
        use_calibration()
        return get_placement()

    @r.post("/pd")
    def post_pd(body: PdFromRunBody) -> dict[str, Any]:
        rep = run_report_fn(body.run)
        fwd = (rep.get("pd") or {}).get("forward")
        if not fwd:
            raise HTTPException(409, "no product detects recorded in that run")
        pos = float(fwd["position_mm"])
        pl.save_geometry(folder_fn(), layout=layout_fn(), pd_gantry_mm=round(pos, 3),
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

    # ---- the ruler: print it on paper, the operator taps the tick at the cylinder's center
    def restore(pending: dict[str, Any]) -> str | None:
        """Put back Meteor's Image X and the selected job from before the ruler (the job only if
        the ruler is still the one selected: a job picked meanwhile stays). Returns a warning when
        Meteor couldn't be reset (the calibration itself is still fine)."""
        current = job_fn()
        if current is not None and getattr(current, "dir", None) is not None \
                and current.dir.name == pending.get("folder"):
            prev = held["prev_job"]
            path = pending.get("previous_job_path")
            if prev is None and path and Path(path).is_dir():
                try:
                    prev = load_job(Path(path))
                except (OSError, ValueError, KeyError):
                    prev = None
            select_job_fn(prev)
        held["prev_job"] = None
        (folder_fn() / RULER_FILE).unlink(missing_ok=True)
        try:
            set_image_x(float(pending["before_mm"]))
        except pl.PlacementError as exc:
            return f"couldn't put Meteor's Image X back to {pending['before_mm']:.2f} mm: {exc}"
        return None

    @r.post("/ruler/print")
    def ruler_print() -> dict[str, Any]:
        if printing_fn():
            raise HTTPException(409, "a print is running — print the ruler after it")
        plan = plan_fn()
        if not plan.meteor_control:
            raise HTTPException(409, "the ruler needs Meteor control on (Print settings › Meteor) "
                                     "so the console can queue it on Meteor")
        if meteor_fn() is None:
            raise HTTPException(409, "Meteor isn't enabled on this operator")
        root = jobs_root_fn()
        if root is None:
            raise HTTPException(409, "no sliced-jobs folder to write the ruler into")
        if pending_ruler() is not None:
            raise HTTPException(409, "a ruler is already waiting to be read — save or cancel it")
        layout, trig, scale = layout_fn(), trigger(), scale_ppm_fn()
        geo = pl.resolve(geometry(layout))
        dia = float(geo["cylinder_diameter_mm"])
        if trig["mode"] == "software":
            edge = geo.get("edge_gantry_mm")
            origin = None if edge is None else float(edge) - float(trig["park_mm"])
        else:
            dist = geo.get("pd_to_edge_mm")
            origin = None if dist is None else float(dist)
        now = meteor_image_x()
        if "error" in now:
            raise HTTPException(409, f"can't read Meteor's Image X: {now['error']}")
        before = float(now["x_mm"])
        if origin is not None:  # 0 at the predicted center
            want = pl.image_x(origin, dia / 2.0 - ruler.ZERO_OFFSET_MM, scale)["meteor_mm"]
        else:  # not calibrated: print where Meteor is now; the pick still says where it landed
            want = before
        if want <= 0:
            raise HTTPException(409, f"the ruler would need Image X {want:.2f} mm, which Meteor "
                                     "can't do — check the saved placement")
        try:
            job_dir = ruler.write_ruler_job(root)
            job = load_job(job_dir)
        except (OSError, ValueError, KeyError) as exc:
            raise HTTPException(409, f"couldn't write the ruler job: {exc}") from exc
        prev = job_fn()
        pending: dict[str, Any] = {
            "folder": job_dir.name, "layout": layout, "trigger": trig, "scale_ppm": scale,
            "cylinder_diameter_mm": dia, "predicted": origin is not None,
            "before_mm": before, "printed_at": time.time(),
            "previous_job_path": str(prev.dir) if prev is not None else None,
        }
        # Saved before Meteor or the selection change, so any failure below can put both back
        # (and a crash leaves a pending ruler the operator can cancel).
        pl._write(folder_fn() / RULER_FILE, pending)
        held["prev_job"] = prev
        run_plan = dataclasses.replace(
            plan, paper_mode=True, n_jet_passes=1, return_pass_jetting=False,
            printing=dataclasses.replace(plan.printing, n_layers=1))
        try:
            try:
                res = set_image_x(want)
            except pl.PlacementError as exc:
                raise HTTPException(409, str(exc)) from exc
            pending["image_x_meteor_mm"] = res["after_mm"]
            pending["image_x_true_mm"] = res["after_mm"] * (1.0 + scale * 1e-6)
            pl._write(folder_fn() / RULER_FILE, pending)
            select_job_fn(job)
            start_print_fn(run_plan, {"ruler": pending})
        except Exception:
            restore(pending)
            raise
        event_fn("placement_ruler_print", {k: pending[k] for k in (
            "folder", "layout", "predicted", "image_x_meteor_mm")})
        return {"folder": job_dir.name, "layout": layout, "predicted": pending["predicted"],
                "image_x": {"meteor_mm": pending["image_x_meteor_mm"],
                            "true_mm": pending["image_x_true_mm"]}}

    @r.post("/ruler/finish")
    def ruler_finish(body: RulerFinishBody) -> dict[str, Any]:
        if printing_fn():
            raise HTTPException(409, "the ruler is still printing — wait for the printhead to "
                                     "go home")
        p = pending_ruler()
        if p is None:
            raise HTTPException(409, "no ruler is waiting to be read")
        if body.value_mm is not None:
            v = float(body.value_mm)
            measured = ruler.measured_part_x(float(p["cylinder_diameter_mm"]), v)
            ix, scale = float(p["image_x_meteor_mm"]), float(p["scale_ppm"])
            if p["trigger"]["mode"] == "software":
                key = "edge_gantry_mm"
                value = pl.edge_from_reference(float(p["trigger"]["park_mm"]), ix, measured, scale)
            else:
                key = "pd_to_edge_mm"
                value = pl.from_reference(ix, measured, scale)
                if not 0 < value < 2000:
                    raise HTTPException(409, f"that gives {value:.2f} mm, which can't be right "
                                             "— check the tick")
            other = "pd_to_edge_mm" if key == "edge_gantry_mm" else "edge_gantry_mm"
            src = f"ruler: {body.picks or f'center at {v:+g}'}"
            pl.save_geometry(folder_fn(), layout=p["layout"],
                             **{key: round(value, 3), other: None, "source": src})
            event_fn("placement_geometry", {key: round(value, 3), "source": src,
                                            "layout": p["layout"]})
            use_calibration()
        warning = restore(p)
        return {**get_placement(), **({"warning": warning} if warning else {})}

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
