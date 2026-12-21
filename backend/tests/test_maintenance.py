"""Nozzle maintenance during a print (Matt 2026-12-15): at any point, finish a jet pass that's in
flight, then park the printhead at the maintenance position (250 mm) with everything else held;
Resume primes at the spittoon, returns the head to where it was and carries on."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import test_api_print as tap
from fastapi.testclient import TestClient
from test_meteor_wiring import _job
from test_ruler_api import FakeMetPrintCal, api, fake  # noqa: F401  (fixtures)


def _head(api: TestClient) -> float:  # noqa: F811
    return float(api.get("/api/status").json()["controller"]["telemetry"]["positions"]["3"])


def _until(cond, timeout: float = 30.0) -> bool:  # noqa: ANN001
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _start(api: TestClient, tmp_path: Path, **plan: Any) -> None:  # noqa: F811
    tap.connect_arm(api)
    jd = _job(tmp_path, 2)
    assert api.post("/api/jobs/select", json={"path": str(jd)}).status_code == 200
    body = {**tap.FAST, "heater_enabled": False, "spit_interval_s": 0, **plan}
    body["printing"] = {**tap.FAST["printing"], "n_layers": 2}
    assert api.put("/api/print-settings", json=body).status_code == 200
    r = api.post("/api/print/start", json={"name": "m", "accept_feed_risk": True,
                                           "accept_prime_risk": True})
    assert r.status_code == 200, r.json()


def test_maintenance_parks_the_head_holds_the_print_and_resume_finishes_it(
        api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    _start(api, tmp_path, maintenance_position_mm=250.0)
    assert _until(lambda: api.get("/api/status").json()["print"]["phase"] == "printing")
    assert api.post("/api/print/maintenance").status_code == 200
    assert _until(lambda: (api.get("/api/status").json()["print"].get("maintenance") or {})
                  .get("active") is True)
    st = api.get("/api/status").json()["print"]
    assert st["state"] == "paused"
    assert _until(lambda: abs(_head(api) - 250.0) < 0.5)
    step = st["step_index"]
    time.sleep(1.0)
    assert api.get("/api/status").json()["print"]["step_index"] == step  # everything holds
    assert api.post("/api/print/resume").status_code == 200
    final = tap.wait_print(api, "done", timeout=60)
    assert final["state"] == "done" and not (final.get("maintenance") or {}).get("active")


def test_maintenance_waits_for_an_armed_page_to_print(
        api: TestClient, fake: FakeMetPrintCal, tmp_path: Path) -> None:  # noqa: F811
    _start(api, tmp_path, paper_mode=True, meteor_control=True, spit_count=0,
           meteor_confirm_timeout_s=20)
    assert _until(lambda: (api.get("/api/status").json()["print"].get("current_step") or {})
                  .get("kind") == "meteor_confirm")  # page 1 armed, not yet printed
    assert api.post("/api/print/maintenance").status_code == 200
    time.sleep(1.0)
    st = api.get("/api/status").json()["print"]
    assert st["state"] == "running" and st["maintenance"]["pending"] is True
    fake.docs[0] = "Printed"
    assert _until(lambda: (api.get("/api/status").json()["print"].get("maintenance") or {})
                  .get("active") is True)


def test_resume_primes_at_the_spittoon_then_returns_the_head(
        api: TestClient, fake: FakeMetPrintCal, tmp_path: Path) -> None:  # noqa: F811
    for i in range(2):
        fake.docs[i] = "Printed"
    _start(api, tmp_path, paper_mode=True, meteor_control=True, spit_count=300,
           prime_repeats=2, purge_position_mm=5.0, maintenance_position_mm=250.0)
    assert api.post("/api/print/maintenance").status_code == 200
    assert _until(lambda: (api.get("/api/status").json()["print"].get("maintenance") or {})
                  .get("active") is True)
    was = api.get("/api/status").json()["print"]["maintenance"]["head_was_mm"]
    svc = api.app.state.meteor  # type: ignore[attr-defined]
    before = len(svc.spits)
    assert api.post("/api/print/resume").status_code == 200
    assert _until(lambda: len(svc.spits) >= before + 2)
    primes = list(svc.spits)[before:before + 2]
    assert [r.count for r in primes] == [300, 300]
    assert all(abs(r.position_mm - 5.0) <= 2.0 for r in primes)
    assert was is not None
    assert tap.wait_print(api, "done", timeout=60)["state"] == "done"


def test_idle_maintenance_parks_the_head_and_done_brings_it_back(
        api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    """No print running (Matt 2026-12-16): NOZZLE MAINTENANCE parks the head at the saved
    maintenance position with the heater off; DONE returns it to where it was."""
    tap.connect_arm(api)
    body = {**tap.FAST, "heater_enabled": False, "maintenance_position_mm": 200.0}
    assert api.put("/api/print-settings", json=body).status_code == 200
    was = _head(api)
    r = api.post("/api/print/maintenance")
    assert r.status_code == 200, r.json()
    m = r.json()["maintenance"]
    assert m["active"] is True and m["idle"] is True and m["position_mm"] == 200.0
    assert r.json()["state"] == "idle"
    assert _until(lambda: abs(_head(api) - 200.0) < 0.5)
    # a print can't start with the head parked for maintenance
    assert api.post("/api/print/start", json={"name": "x", "accept_feed_risk": True,
                                               "accept_prime_risk": True}).status_code == 409
    r = api.post("/api/print/maintenance/end")
    assert r.status_code == 200, r.json()
    assert r.json()["maintenance"]["active"] is False
    assert _until(lambda: abs(_head(api) - was) < 0.5)


def test_done_is_refused_for_maintenance_during_a_print(
        api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    _start(api, tmp_path, maintenance_position_mm=250.0)
    assert _until(lambda: api.get("/api/status").json()["print"]["phase"] == "printing")
    assert api.post("/api/print/maintenance").status_code == 200
    assert _until(lambda: (api.get("/api/status").json()["print"].get("maintenance") or {})
                  .get("active") is True)
    r = api.post("/api/print/maintenance/end")
    assert r.status_code == 409 and "RESUME" in r.json()["detail"]


def test_axes_are_locked_while_parked_for_maintenance(
        api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    """Matt 2026-12-17: hands are at the head during nozzle maintenance, so nothing may move an
    axis (above all the printhead gantry) until DONE/RESUME. STOP stays allowed."""
    tap.connect_arm(api)
    body = {**tap.FAST, "heater_enabled": False, "maintenance_position_mm": 200.0}
    assert api.put("/api/print-settings", json=body).status_code == 200
    assert api.post("/api/print/maintenance").status_code == 200
    assert _until(lambda: abs(_head(api) - 200.0) < 0.5)
    for path, body in (("/api/motion/move", {"axis": 3, "mode": "abs", "mm": 50.0}),
                       ("/api/motion/move", {"axis": 4, "mode": "rel", "mm": 5.0}),
                       ("/api/motion/home", {"axes": [3]}),
                       ("/api/motion/home", {}),
                       ("/api/meteor/spit", {"count": 10, "park": True})):
        r = api.post(path, json=body)
        assert r.status_code == 409 and "maintenance" in r.json()["detail"], (path, r.json())
    assert api.post("/api/motion/stop", json={}).status_code == 200
    time.sleep(0.5)
    assert abs(_head(api) - 200.0) < 0.5  # nothing moved
    assert api.post("/api/print/maintenance/end").status_code == 200
    assert _until(lambda: abs(_head(api) - 200.0) > 1.0)  # DONE moves it back
    assert _until(lambda: api.post("/api/motion/move",
                                   json={"axis": 4, "mode": "rel", "mm": 1.0}).status_code == 200)


def test_stopping_the_print_during_maintenance_leaves_done_working(
        api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    """Lab 2026-12-21: the print stopped while parked for maintenance; RESUME was gone (no paused
    print) and DONE was hidden and refused, so the axes stayed locked for good."""
    _start(api, tmp_path, maintenance_position_mm=250.0)
    assert _until(lambda: api.get("/api/status").json()["print"]["phase"] == "printing")
    assert api.post("/api/print/maintenance").status_code == 200
    assert _until(lambda: (api.get("/api/status").json()["print"].get("maintenance") or {})
                  .get("active") is True)
    assert api.post("/api/print/abort").status_code == 200
    assert api.get("/api/status").json()["print"]["state"] == "aborted"
    tap.connect_arm(api)  # the abort's stop may disarm
    r = api.post("/api/print/maintenance/end")
    assert r.status_code == 200, r.json()
    assert r.json()["maintenance"]["active"] is False
