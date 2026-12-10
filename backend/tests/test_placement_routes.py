"""Placement routes with a fake Meteor that keeps an Image X, and a real ladder job."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from vention_printer_interface.analysis.nozzle_ladder import write_ladder_job
from vention_printer_interface.api.placement_routes import build_placement_router, page_footprint_mm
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
        folder = write_ladder_job(jobs_root, first=1, last=200).name
        self.job = next(j for j in JobStore([jobs_root]).scan() if j.dir.name == folder)
        self.selected: Any = self.job
        self.meteor: Any = self.svc
        self.printing = False
        self.scale = 0.0
        self.snapshot: dict[str, Any] = {"telemetry": {
            "positions": {"3": 495.0}, "referenced": {"3": True}, "motion_complete": {"3": True}}}
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.report: dict[str, Any] = {"pd": {"forward": {"position_mm": 180.04, "n": 30,
                                                          "uncertainty_mm": 0.035}}}
        router, self.apply_for_print = build_placement_router(
            folder_fn=lambda: self.folder, job_fn=lambda: self.selected,
            meteor_fn=lambda: self.meteor, scale_ppm_fn=lambda: self.scale,
            snapshot_fn=lambda: self.snapshot, printing_fn=lambda: self.printing,
            run_report_fn=lambda run: self.report,
            event_fn=lambda k, d: self.events.append((k, d)))
        app = FastAPI()
        app.include_router(router)
        self.c = TestClient(app)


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
    assert rig.c.put("/api/placement/settings", json={"auto": True}).status_code == 409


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
    a = rig.c.post("/api/placement/apply").json()["applied"]
    assert a["before_mm"] == 355.0 and a["after_mm"] == pytest.approx(325.0)
    assert rig.client.image_positions == "325.00,0"
    assert ("image_x_set" in [k for k, _ in rig.events])
    # back to centred
    d = rig.c.put("/api/placement/job", json={"part_x_mm": None}).json()
    assert d["plan"]["centred"]


def test_test_print_and_jog_methods(rig: Rig) -> None:
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    d = rig.c.post("/api/placement/geometry", json={
        "method": "test", "commanded_part_x_mm": 10.0, "measured_part_x_mm": 11.5}).json()
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(313.5)
    assert rig.c.post("/api/placement/geometry", json={"method": "jog"}).status_code == 409
    rig.c.post("/api/placement/pd", json={"run": "r1"})
    d = rig.c.post("/api/placement/geometry", json={"method": "jog"}).json()
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(495.0 - 180.04)
    rig.snapshot["telemetry"]["referenced"]["3"] = False
    assert rig.c.post("/api/placement/geometry", json={"method": "jog"}).status_code == 409
    rig.report = {"pd": None}
    assert rig.c.post("/api/placement/pd", json={"run": "r2"}).status_code == 409


def test_scale_correction_reaches_meteor(rig: Rig) -> None:
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    rig.c.put("/api/placement/job", json={"part_x_mm": 10.0})
    rig.scale = 1000.0
    a = rig.c.post("/api/placement/apply").json()["applied"]
    assert a["after_mm"] == pytest.approx(round(325.0 / 1.001, 2))


def test_print_start_hook(rig: Rig) -> None:
    assert rig.apply_for_print() is None  # off: Meteor's value is left alone
    rig.c.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 315.0})
    rig.c.put("/api/placement/settings", json={"auto": True})
    done = rig.apply_for_print()
    assert done is not None and done["reason"] == "print start"
    # Meteor refuses (Setup window open): print start is refused with the reason
    rig.client.refuse = "CommandUnavailable"
    with pytest.raises(HTTPException) as ei:
        rig.apply_for_print()
    assert ei.value.status_code == 409 and "Setup window" in str(ei.value.detail)
    # Meteor stores something else: caught by the read-back
    rig.client.refuse, rig.client.drift = None, 0.5
    with pytest.raises(HTTPException) as ei:
        rig.apply_for_print()
    assert "reports Image X" in str(ei.value.detail)
    # a part that doesn't fit is refused before anything is sent
    rig.client.drift = 0.0
    rig.c.put("/api/placement/job", json={"part_x_mm": 90.0})
    before = rig.client.image_positions
    with pytest.raises(HTTPException) as ei:
        rig.apply_for_print()
    assert "doesn't fit" in str(ei.value.detail) and rig.client.image_positions == before
    # no Meteor at all
    rig.c.put("/api/placement/job", json={"part_x_mm": None})
    rig.meteor = None
    with pytest.raises(HTTPException):
        rig.apply_for_print()
    # no job selected: nothing to place
    rig.selected = None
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
