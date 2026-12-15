"""Placement routes with a fake Meteor that keeps an Image X, and a real ladder job."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from vention_printer_interface.analysis.nozzle_ladder import write_ladder_job
from vention_printer_interface.api.placement_routes import build_placement_router, page_footprint_mm
from vention_printer_interface.control import placement as pl
from vention_printer_interface.control import ruler
from vention_printer_interface.control.print_settings import PrintSettings
from vention_printer_interface.jobs.store import JobStore
from vention_printer_interface.meteor_remote import MeteorError


class FakeMeteorClient:
    def __init__(self) -> None:
        self.image_positions = "355.00,0"
        self.refuse: str | None = None
        self.drift = 0.0  # Meteor storing something other than what was sent

    def get_calibration(self) -> dict[str, Any]:
        return {"ImagePositions": self.image_positions}

    def update_calibration(self, **sections: Any) -> dict[str, Any]:
        if self.refuse:
            raise MeteorError("UpdateCalibrationReq", self.refuse)
        x, _, y = str(sections["ImagePositions"]).partition(",")
        self.image_positions = f"{float(x) + self.drift:.2f},{y}"
        return {"result": "Success"}


class Rig:
    def __init__(self, tmp: Path) -> None:
        self.folder = tmp / "cal"
        self.client = FakeMeteorClient()
        self.svc = SimpleNamespace(client=self.client, ensure_connected=lambda: None)
        jobs_root = tmp / "jobs"
        jobs_root.mkdir()
        self.jobs_root: Path | None = jobs_root
        folder = write_ladder_job(jobs_root, first=1, last=200).name
        self.job = next(j for j in JobStore([jobs_root]).scan() if j.dir.name == folder)
        self.selected: Any = self.job
        self.meteor: Any = self.svc
        self.printing = False
        self.plan = PrintSettings()  # sensor mode (no Meteor control) by default
        self.scale = 0.0
        self.snapshot: dict[str, Any] = {"telemetry": {
            "positions": {"3": 495.0}, "referenced": {"3": True}, "motion_complete": {"3": True}}}
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.layout = "standard"
        self.started: list[tuple[Any, dict[str, Any]]] = []
        self.start_error: str | None = None
        self.report: dict[str, Any] = {"pd": {"forward": {"position_mm": 180.04, "n": 30,
                                                          "uncertainty_mm": 0.035}}}
        router, self.apply_for_print = build_placement_router(
            folder_fn=lambda: self.folder, job_fn=lambda: self.selected,
            meteor_fn=lambda: self.meteor, scale_ppm_fn=lambda: self.scale,
            snapshot_fn=lambda: self.snapshot, printing_fn=lambda: self.printing,
            plan_fn=lambda: self.plan,
            run_report_fn=lambda run: self.report,
            event_fn=lambda k, d: self.events.append((k, d)),
            layout_fn=lambda: self.layout, jobs_root_fn=lambda: self.jobs_root,
            select_job_fn=self.select, start_print_fn=self.start)
        app = FastAPI()
        app.include_router(router)
        self.c = TestClient(app)


    def select(self, job: Any) -> None:
        self.selected = job

    def start(self, plan: Any, extra: dict[str, Any]) -> None:
        if self.start_error:
            raise HTTPException(409, self.start_error)
        self.started.append((plan, extra))


@pytest.fixture()
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def test_footprint_from_the_page(rig: Rig) -> None:
    bx, by = page_footprint_mm(rig.job)
    assert bx is not None and by is not None
    assert by == pytest.approx(200 * 25.4 / 720, abs=0.05)  # 200 nozzles tall


def test_overview_before_calibration(rig: Rig) -> None:
    d = rig.c.get("/api/placement").json()
    assert d["auto"] is False and d["meteor"] == {"x_mm": 355.0, "y": "0"}
    assert d["plan"]["centred"] and "isn't measured" in d["plan"]["problems"][0]
    assert rig.c.put("/api/placement/settings", json={"auto": True}).status_code == 410


def test_measure_place_and_apply(rig: Rig) -> None:
    # from a reference print: Image X 355 put the image 40 mm into the cylinder
    d = rig.c.post("/api/placement/geometry", json={"method": "reference",
                                                    "measured_part_x_mm": 40.0}).json()
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(315.0)
    plan = d["plan"]
    assert plan["image_x"]["meteor_mm"] == pytest.approx(315.0 + plan["default_part_x_mm"])
    # place the part 10 mm in, then apply
    d = rig.c.put("/api/placement/job", json={"part_x_mm": 10.0}).json()
    assert d["plan"]["part_x_mm"] == 10.0 and not d["plan"]["centred"]
    a = rig.c.post("/api/placement/apply").json()["applied"]  # "send Image X now"
    assert a["before_mm"] == 355.0 and a["after_mm"] == pytest.approx(325.0)
    assert rig.client.image_positions == "325.00,0"
    # back to centred
    d = rig.c.put("/api/placement/job", json={"part_x_mm": None}).json()
    assert d["plan"]["centred"]


def test_test_print_and_jog_methods(rig: Rig) -> None:
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    d = rig.c.post("/api/placement/geometry", json={
        "method": "test", "commanded_part_x_mm": 10.0, "measured_part_x_mm": 11.5}).json()
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(313.5)
    # jog records the edge's gantry position; the sensor distance needs the PD position too
    d = rig.c.post("/api/placement/geometry", json={"method": "jog"}).json()
    assert d["geometry"]["edge_gantry_mm"] == 495.0 and d["geometry"]["pd_to_edge_mm"] is None
    assert "isn't measured" in d["plan"]["problems"][0]
    d = rig.c.post("/api/placement/pd", json={"run": "r1"}).json()
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(495.0 - 180.04)
    assert d["plan"]["origin_to_edge_mm"] == pytest.approx(495.0 - 180.04)
    rig.snapshot["telemetry"]["referenced"]["3"] = False
    assert rig.c.post("/api/placement/geometry", json={"method": "jog"}).status_code == 409
    rig.report = {"pd": None}
    assert rig.c.post("/api/placement/pd", json={"run": "r2"}).status_code == 409


def test_scale_correction_is_in_the_computed_image_x(rig: Rig) -> None:
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    rig.c.put("/api/placement/job", json={"part_x_mm": 10.0})
    rig.scale = 1000.0
    d = rig.c.get("/api/placement").json()
    assert d["plan"]["image_x"]["meteor_mm"] == pytest.approx(325.0 / 1.001, abs=0.01)


def test_print_start_sets_image_x_for_each_job_once_calibrated(rig: Rig) -> None:
    # Matt 2026-12-15: center every job automatically — VPI sets Image X at each print start
    assert rig.apply_for_print() is None  # not calibrated: Meteor's value is left alone
    assert rig.client.image_positions == "355.00,0"
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    done = rig.apply_for_print()
    plan = rig.c.get("/api/placement").json()["plan"]
    assert done is not None and done["reason"] == "print start"
    assert rig.client.image_positions == f"{plan['image_x']['meteor_mm']:.2f},0"
    assert plan["image_x"]["meteor_mm"] == pytest.approx(
        315.0 + plan["default_part_x_mm"], abs=0.01)


def test_a_page_wider_than_the_bore_still_prints_centered(rig: Rig) -> None:
    # the GT logo: a 110 mm page around a 34 mm part — the page overflowing the bore is a warning
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    rig.c.put("/api/placement/settings", json={"cylinder_diameter_mm": 50.0})
    assert rig.c.get("/api/placement").json()["plan"]["fit_problems"]
    assert rig.apply_for_print() is not None


def test_meteor_refusing_the_image_x_refuses_the_print_start(rig: Rig) -> None:
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    rig.client.refuse = "CommandUnavailable"
    with pytest.raises(HTTPException) as ei:
        rig.apply_for_print()
    assert ei.value.status_code == 409 and "Setup window" in str(ei.value.detail)
    rig.client.refuse = None
    rig.meteor = None  # no Meteor on this operator: nothing to set
    assert rig.apply_for_print() is None


def test_guards(rig: Rig) -> None:
    rig.printing = True
    assert rig.c.put("/api/placement/job", json={"part_x_mm": 5.0}).status_code == 409
    assert rig.c.post("/api/placement/apply").status_code == 409
    rig.printing = False
    rig.selected = None
    assert rig.c.put("/api/placement/job", json={"part_x_mm": 5.0}).status_code == 409
    bad = rig.c.post("/api/placement/geometry", json={"method": "reference"})
    assert bad.status_code == 409 and "required" in bad.json()["detail"]
    d = rig.c.put("/api/placement/settings", json={"cylinder_diameter_mm": 101.6}).json()
    assert d["geometry"]["cylinder_diameter_mm"] == 101.6


# ------------------------------------------------------------------------------ software PD
def software(rig: Rig, park: float = 120.0) -> None:
    rig.plan = dataclasses.replace(PrintSettings(), meteor_control=True, meteor_trigger="force_pd",
                                   pd_park_mm=park)


def test_software_pd_jog_to_the_edge(rig: Rig) -> None:
    software(rig)
    d = rig.c.get("/api/placement").json()
    assert d["trigger"] == {"mode": "software", "park_mm": 120.0}
    assert "gantry position isn't measured" in d["plan"]["problems"][0]
    # no PD sensor needed: the nozzle line is over the edge at 495 mm right now
    d = rig.c.post("/api/placement/geometry", json={"method": "jog"}).json()
    assert d["geometry"]["edge_gantry_mm"] == 495.0
    d = rig.c.put("/api/placement/job", json={"part_x_mm": 10.0}).json()
    assert d["plan"]["image_x"]["true_mm"] == pytest.approx(495.0 - 120.0 + 10.0)


def test_software_pd_reference_and_conversion(rig: Rig) -> None:
    software(rig, park=100.0)
    # a software-PD print fired at 100 mm with Image X 355 landed 40 mm in: edge at 415 mm
    d = rig.c.post("/api/placement/geometry", json={"method": "reference",
                                                    "measured_part_x_mm": 40.0}).json()
    assert d["geometry"]["edge_gantry_mm"] == pytest.approx(415.0)
    # once the PD sensor's position is known, the sensor distance follows (and vice versa)
    rig.c.post("/api/placement/pd", json={"run": "r1"})
    g = rig.c.get("/api/placement").json()["geometry"]
    assert g["pd_to_edge_mm"] == pytest.approx(415.0 - 180.04) and g["pd_to_edge_derived"]
    rig.plan = PrintSettings()  # back to the sensor
    p = rig.c.get("/api/placement").json()["plan"]
    assert p["trigger"]["mode"] == "sensor"
    assert p["origin_to_edge_mm"] == pytest.approx(415.0 - 180.04)


def test_software_pd_manual_and_test_correction(rig: Rig) -> None:
    software(rig)
    rig.c.post("/api/placement/geometry", json={"method": "manual", "edge_gantry_mm": 400.0})
    d = rig.c.post("/api/placement/geometry", json={
        "method": "test", "commanded_part_x_mm": 10.0, "measured_part_x_mm": 9.0}).json()
    assert d["geometry"]["edge_gantry_mm"] == pytest.approx(401.0)
    assert rig.c.post("/api/placement/geometry",
                      json={"method": "manual", "pd_to_edge_mm": 300.0}).status_code == 409


def test_software_pd_park_checks(rig: Rig) -> None:
    software(rig, park=480.0)
    rig.c.post("/api/placement/geometry", json={"method": "manual", "edge_gantry_mm": 495.0})
    rig.c.put("/api/placement/job", json={"part_x_mm": 1.0})
    p = rig.c.get("/api/placement").json()["plan"]
    # 16 mm of run-up, but 100 mm/s at 500 mm/s^2 needs 10 mm: fine; at 300 mm/s it needs 90
    assert not p["warnings"]
    rig.plan = dataclasses.replace(rig.plan, printing=dataclasses.replace(
        rig.plan.printing, printhead_speed=300.0))
    p = rig.c.get("/api/placement").json()["plan"]
    assert p["warnings"] and "before the gantry reaches" in p["warnings"][0]
    software(rig, park=600.0)  # parked past the cylinder: impossible
    p = rig.c.get("/api/placement").json()["plan"]
    assert "past where the image starts" in p["problems"][0]



# ------------------------------------------------------------------------------ ruler
def meteor_on(rig: Rig) -> None:
    rig.plan = dataclasses.replace(PrintSettings(), meteor_control=True)


def test_ruler_prints_at_meteors_own_image_x_even_when_calibrated(rig: Rig) -> None:
    # Matt 2026-12-15: Image X/Y are set in MetIndustrial (355/0); VPI never writes them
    meteor_on(rig)
    saved_plan = rig.plan
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    r = rig.c.post("/api/placement/ruler/print").json()
    assert rig.client.image_positions == "355.00,0"
    assert r["predicted"] is False and r["image_x"]["meteor_mm"] == 355.0
    assert rig.selected.dir.name == r["folder"] and "PLACEMENTRULER" in rig.selected.dir.name
    plan, extra = rig.started[0]
    assert plan.paper_mode and plan.n_jet_passes == 1 and plan.printing.n_layers == 1
    assert plan.return_pass_jetting is False
    assert rig.plan is saved_plan and not saved_plan.paper_mode  # saved settings untouched
    assert extra["ruler"]["folder"] == r["folder"]


def test_send_image_x_now_forces_the_jobs_value_onto_meteor(rig: Rig) -> None:
    # Matt 2026-12-15: "we need a way to force vpi to send the image x command"
    assert rig.c.post("/api/placement/apply").status_code == 409  # not calibrated yet
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    d = rig.c.post("/api/placement/apply").json()
    want = d["plan"]["image_x"]["meteor_mm"]
    assert d["applied"]["after_mm"] == pytest.approx(want, abs=0.01)
    assert rig.client.image_positions == f"{want:.2f},0"
    rig.printing = True
    assert rig.c.post("/api/placement/apply").status_code == 409
    assert rig.c.put("/api/placement/settings", json={"auto": True}).status_code == 410  # no switch


def test_ruler_finish_saves_and_restores(rig: Rig) -> None:
    meteor_on(rig)
    ladder = rig.selected
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    rig.c.post("/api/placement/ruler/print")
    d = rig.c.post("/api/placement/ruler/finish",
                   json={"value_mm": 3.0, "picks": "middle +3"}).json()
    # measured from Meteor's own 355: the page start sat 49.6 - (92 + 3) mm into the cylinder
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(
        pl.from_reference(355.0, ruler.measured_part_x(99.2, 3.0)), abs=0.01)
    assert d["geometry"]["source"].startswith("ruler")
    assert rig.client.image_positions == "355.00,0" and rig.selected is ladder
    assert d["ruler"] is None and not (rig.folder / "ruler_pending.json").exists()
    assert d["layouts"]["standard"]["calibrated"] is True


def test_ruler_cancel_saves_nothing(rig: Rig) -> None:
    meteor_on(rig)
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    rig.c.post("/api/placement/ruler/print")
    d = rig.c.post("/api/placement/ruler/finish", json={"value_mm": None}).json()
    assert d["geometry"]["pd_to_edge_mm"] == 300.0 and rig.client.image_positions == "355.00,0"


def test_ruler_uncalibrated_uses_meteors_image_x(rig: Rig) -> None:
    meteor_on(rig)
    r = rig.c.post("/api/placement/ruler/print").json()
    assert r["predicted"] is False and rig.client.image_positions == "355.00,0"
    d = rig.c.post("/api/placement/ruler/finish", json={"value_mm": 0.0}).json()
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(
        pl.from_reference(355.0, ruler.measured_part_x(99.2, 0.0)))


def test_ruler_needs_meteor_control(rig: Rig) -> None:
    r = rig.c.post("/api/placement/ruler/print")
    assert r.status_code == 409 and "Meteor control" in r.json()["detail"]
    meteor_on(rig)
    rig.meteor = None
    assert rig.c.post("/api/placement/ruler/print").status_code == 409


def test_ruler_start_refused_restores_everything(rig: Rig) -> None:
    meteor_on(rig)
    ladder = rig.selected
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    rig.start_error = "not armed — press ARM to take control of the printer"
    r = rig.c.post("/api/placement/ruler/print")
    assert r.status_code == 409 and "not armed" in r.json()["detail"]
    assert rig.client.image_positions == "355.00,0" and rig.selected is ladder
    assert not (rig.folder / "ruler_pending.json").exists()


def test_ruler_refused_while_printing(rig: Rig) -> None:
    meteor_on(rig)
    rig.c.post("/api/placement/ruler/print")
    rig.printing = True
    assert rig.c.post("/api/placement/ruler/finish", json={"value_mm": 1.0}).status_code == 409
    assert rig.c.post("/api/placement/ruler/print").status_code == 409


def test_ruler_flipped_saves_only_the_flipped_layout(rig: Rig) -> None:
    meteor_on(rig)
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    rig.layout = "flipped"
    r = rig.c.post("/api/placement/ruler/print").json()
    assert r["layout"] == "flipped" and r["predicted"] is False
    d = rig.c.post("/api/placement/ruler/finish", json={"value_mm": 0.0}).json()
    assert d["layout"] == "flipped" and d["layouts"]["flipped"]["calibrated"] is True
    assert pl.load_geometry(rig.folder)["pd_to_edge_mm"] == 300.0


def test_ruler_software_pd_saves_the_edge(rig: Rig) -> None:
    software(rig)
    rig.c.post("/api/placement/geometry", json={"method": "manual", "edge_gantry_mm": 495.0})
    rig.c.post("/api/placement/ruler/print")
    ix = 355.0  # the ruler prints at Meteor's own Image X
    d = rig.c.post("/api/placement/ruler/finish", json={"value_mm": -2.0}).json()
    assert d["geometry"]["edge_gantry_mm"] == pytest.approx(
        pl.edge_from_reference(120.0, ix, ruler.measured_part_x(99.2, -2.0)), abs=0.01)


def test_ruler_start_crash_restores_everything(rig: Rig) -> None:
    meteor_on(rig)
    ladder = rig.selected

    def boom(plan: Any, extra: dict[str, Any]) -> None:
        raise RuntimeError("recorder disk full")

    rig.start = boom  # type: ignore[method-assign]
    router_app = FastAPI()
    router, _ = build_placement_router(
        folder_fn=lambda: rig.folder, job_fn=lambda: rig.selected, meteor_fn=lambda: rig.meteor,
        scale_ppm_fn=lambda: rig.scale, snapshot_fn=lambda: rig.snapshot,
        printing_fn=lambda: rig.printing, plan_fn=lambda: rig.plan,
        run_report_fn=lambda run: rig.report, event_fn=lambda k, d: None,
        layout_fn=lambda: rig.layout, jobs_root_fn=lambda: rig.jobs_root,
        select_job_fn=rig.select, start_print_fn=boom)
    router_app.include_router(router)
    with pytest.raises(RuntimeError):
        TestClient(router_app).post("/api/placement/ruler/print")
    assert rig.client.image_positions == "355.00,0" and rig.selected is ladder
    assert not (rig.folder / "ruler_pending.json").exists()


def test_ruler_finish_keeps_a_job_picked_meanwhile(rig: Rig) -> None:
    meteor_on(rig)
    rig.c.post("/api/placement/ruler/print")
    assert rig.jobs_root is not None
    other_dir = write_ladder_job(rig.jobs_root / "other", first=1, last=100)
    other = next(j for j in JobStore([rig.jobs_root / "other"]).scan() if j.dir == other_dir)
    rig.selected = other  # the operator picked another job in Jobs while the ruler was pending
    rig.c.post("/api/placement/ruler/finish", json={"value_mm": None})
    assert rig.selected is other
