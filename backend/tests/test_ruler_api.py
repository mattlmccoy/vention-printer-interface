"""Placement ruler end to end: the real app on the simulator, a fake MetPrint that also keeps an
Image X, a paper print of the ruler, then the pick saved and everything put back."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import test_api_print as tap
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint
from test_meteor_wiring import _job

from vention_printer_interface.api.app import create_app
from vention_printer_interface.meteor_remote import MeteorClient


class FakeMetPrintCal(FakeMetPrint):
    """FakeMetPrint plus Meteor's calibration (only ImagePositions)."""

    def __init__(self) -> None:
        super().__init__()
        self.image_positions = "355.00,0"

    def _reply(self, m: dict) -> dict:
        base = super()._reply(m)
        if m["cmd"] == "GetCalibrationReq":
            base["ImagePositions"] = self.image_positions
        if m["cmd"] == "UpdateCalibrationReq" and "ImagePositions" in m:
            x, _, y = str(m["ImagePositions"]).partition(",")
            self.image_positions = f"{float(x):.2f},{y}"
        return base


@pytest.fixture()
def fake() -> FakeMetPrintCal:
    return FakeMetPrintCal()


@pytest.fixture()
def api(tmp_path: Path, fake: FakeMetPrintCal) -> Iterator[TestClient]:
    app = create_app(
        backend="none", experiments_root=tmp_path, poll_interval_s=0.05, print_min_wait_s=0.1,
        print_step_timeout_s=5.0, jobs_roots=[tmp_path / "jobs"],
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
    )
    with TestClient(app) as c:
        yield c


def test_ruler_paper_print_then_pick(api: TestClient, fake: FakeMetPrintCal,
                                     tmp_path: Path) -> None:
    tap.connect_arm(api)
    jd = _job(tmp_path)
    assert api.post("/api/jobs/select", json={"path": str(jd)}).status_code == 200
    plan: dict[str, Any] = {**tap.FAST, "heater_enabled": False, "meteor_control": True,
                            "spit_count": 0, "meteor_confirm_timeout_s": 3}
    assert api.put("/api/print-settings", json=plan).status_code == 200
    api.post("/api/placement/geometry", json={"method": "manual", "pd_to_edge_mm": 300.0})
    fake.docs[0] = "Printed"

    r = api.post("/api/placement/ruler/print")
    assert r.status_code == 200, r.json()
    assert r.json()["predicted"] is False
    assert fake.image_positions == "355.00,0"  # Meteor's own value: never written
    assert api.get("/api/status").json()["job"]["name"].startswith("PLACEMENTRULER")
    final = tap.wait_print(api, "done")
    assert final["state"] == "done", final
    added = [m for m in fake.received if m["cmd"] == "AddPrintJobReq"]
    assert added and "PLACEMENTRULER" in str(added[-1].get("filename"))
    assert api.get("/api/print-settings").json()["plan"]["paper_mode"] is False

    d = api.post("/api/placement/ruler/finish",
                 json={"value_mm": 2.0, "picks": "middle +2"}).json()
    # measured from Meteor's 355: the page start sat 49.6 - (92 + 2) mm into the cylinder
    assert d["geometry"]["pd_to_edge_mm"] == pytest.approx(355.0 + 44.4, abs=0.01)
    assert d["auto"] is False
    assert fake.image_positions == "355.00,0"
    assert api.get("/api/status").json()["job"]["folder"] == jd.name


def test_a_paper_print_that_faults_on_meteor_sends_the_printhead_home(
        api: TestClient, fake: FakeMetPrintCal, tmp_path: Path) -> None:
    # Lab 2026-12-15: the ruler printed but Meteor never said Printed; the fault left the head out
    # over the bed. A paper print moves only the printhead, so after a Meteor fault it goes home.
    tap.connect_arm(api)
    jd = _job(tmp_path)
    assert api.post("/api/jobs/select", json={"path": str(jd)}).status_code == 200
    plan: dict[str, Any] = {**tap.FAST, "heater_enabled": False, "meteor_control": True,
                            "spit_count": 0, "meteor_confirm_timeout_s": 1}
    assert api.put("/api/print-settings", json=plan).status_code == 200
    # fake.docs left unset: the page never reports Printed
    assert api.post("/api/placement/ruler/print").status_code == 200
    final = tap.wait_print(api, "fault", timeout=60)
    assert final["state"] == "fault" and "meteor_confirm" in final["reason"]
    home = api.get("/api/print-settings").json()["plan"]["printhead_home_mm"]
    end = time.monotonic() + 30
    pos = None
    while time.monotonic() < end:
        pos = api.get("/api/status").json()["controller"]["telemetry"]["positions"]["3"]
        if abs(pos - home) < 0.5:
            break
        time.sleep(0.1)
    assert pos is not None and abs(pos - home) < 0.5, pos
