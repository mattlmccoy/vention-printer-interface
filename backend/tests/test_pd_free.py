"""PD-free printing: software product detect at one known park, and multi-page layers under
Meteor control."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest
from test_meteor_wiring import meteor_plan

from vention_printer_interface.control.meteor_service import PARK_TOL_MM, MeteorService
from vention_printer_interface.control.print_settings import (
    PRINTHEAD,
    Step,
    compile_print,
    pd_park_position,
)
from vention_printer_interface.meteor_remote import MeteorError


def meteor_steps(plan: Any) -> list[Step]:
    return [s for s in compile_print(plan) if s.kind.startswith("meteor_")
            or (s.kind == "move_abs" and s.label == "PD park")]


def test_force_pd_parks_before_every_pass() -> None:
    plan = meteor_plan(meteor_trigger="force_pd", n_jet_passes=2, pd_park_mm=120.0)
    steps = list(compile_print(plan))
    trig = [s for s in steps if s.kind == "meteor_trigger"]
    assert len(trig) == 2 * plan.printing.n_layers
    for t in trig:
        assert t.value == 120.0 and t.axis == PRINTHEAD
        # the step right before is the wait after the park move
        i = steps.index(t)
        assert steps[i - 1].kind == "wait"
        assert steps[i - 2].kind == "move_abs" and steps[i - 2].value == 120.0
        assert steps[i - 2].label == "PD park"
    assert [t.pass_no for t in trig[:2]] == [0, 1]
    conf = [s for s in steps if s.kind == "meteor_confirm"]
    assert [c.pass_no for c in conf[:2]] == [0, 1]


def test_external_pd_has_no_park() -> None:
    plan = meteor_plan(n_jet_passes=2)
    trig = [s for s in compile_print(plan) if s.kind == "meteor_trigger"]
    assert all(t.value is None for t in trig)
    assert not any(s.label == "PD park" for s in compile_print(plan))


def test_park_defaults_to_printhead_start() -> None:
    plan = meteor_plan(meteor_trigger="force_pd")
    assert pd_park_position(plan) == plan.printhead_start_mm
    assert dataclasses.replace(plan, pd_park_mm=80.0).pd_park_mm == 80.0


# ------------------------------------------------------------------------------ the executor
class FakeClient:
    def __init__(self) -> None:
        self.force_pds = 0
        self.added: list[dict[str, Any]] = []

    def force_pd(self) -> None:
        self.force_pds += 1

    def encoder(self) -> dict[str, Any]:
        return {"scanningabsxcount": 4321, "frequency": 0, "pdcount": 0}


def service(plan: Any, *, pos: float | None = 120.0, moving: bool = False, ref: bool = True,
            job: Any = None) -> tuple[MeteorService, FakeClient]:
    tel = {"positions": {"3": pos} if pos is not None else {}, "referenced": {"3": ref},
           "motion_complete": {"3": not moving}}
    c = FakeClient()
    svc = MeteorService(c, snapshot_fn=lambda: {"telemetry": tel},  # type: ignore[arg-type]
                        plan_fn=lambda: plan, job_fn=lambda: job)
    svc.park_settle_s = 0.0  # these snapshots never change: refuse at once
    return svc, c


def trigger_step(park: float | None) -> Step:
    return Step(0, "printing", 1, "meteor_trigger", PRINTHEAD if park is not None else None, park,
                "trigger page", print_layer=1, pass_no=0)


def test_software_pd_fires_only_at_the_park() -> None:
    plan = meteor_plan(meteor_trigger="force_pd", pd_park_mm=120.0)
    svc, c = service(plan, pos=120.1)
    out = svc.run_step(trigger_step(120.0))
    assert c.force_pds == 1 and out["park_mm"] == 120.1 and out["park_encoder_px"] == 4321
    for kw, why in ((dict(pos=120.0 + PARK_TOL_MM + 0.05), "not at the PD park"),
                    (dict(moving=True), "still moving"),
                    (dict(ref=False), "not referenced"),
                    (dict(pos=None), "unknown")):
        svc2, c2 = service(plan, **kw)  # type: ignore[arg-type]
        with pytest.raises(MeteorError) as ei:
            svc2.run_step(trigger_step(120.0))
        assert why in str(ei.value) and c2.force_pds == 0


def test_external_trigger_ignores_the_park() -> None:
    plan = meteor_plan()
    svc, c = service(plan, pos=None)
    svc.run_step(trigger_step(None))
    assert c.force_pds == 0  # the sensor fires it, not VPI


def test_arm_requires_one_jet_pass_per_page() -> None:
    job = SimpleNamespace(name="T2", pages_per_layer=2, layer_count=4)
    svc, _ = service(meteor_plan(n_jet_passes=1), job=job)
    svc.ensure_connected = lambda: None  # type: ignore[method-assign]
    with pytest.raises(MeteorError) as ei:
        svc.run_step(Step(0, "setup", 0, "meteor_arm"))
    assert "2 pages per layer" in str(ei.value) and "set jet passes to 2" in str(ei.value)


# ------------------------------------------------------------------------------ end to end
class RecordingMeteor:
    """A Meteor that records where the printhead was at every software PD and which documents
    were confirmed."""

    def __init__(self, position: Any) -> None:
        self.position = position
        self.pd_at: list[float] = []
        self.docs: list[int] = []
        self.added: dict[str, Any] = {}
        self.host = "localhost"

    def connect(self) -> RecordingMeteor:
        return self

    def add_job(self, jobid: str, filename: str, repeatnum: int = 1, **kw: Any) -> dict[str, Any]:
        self.added = {"filename": filename, **kw}
        return {}

    def force_pd(self) -> None:
        self.pd_at.append(self.position())

    def doc_state(self, jobid: str, doc: int) -> dict[str, Any]:
        self.docs.append(doc)
        return {"docState": "Printed"}

    def encoder(self) -> dict[str, Any]:
        return {"scanningabsxcount": 0}

    def __getattr__(self, name: str) -> Any:  # start, stop, delete_job, ...
        return lambda *a, **k: {}


def test_two_pass_software_pd_print_end_to_end(tmp_path: Any) -> None:
    from test_print_controller import fast_plan, make, wait

    rc, c, _t = make()
    meteor = RecordingMeteor(lambda: float(c.snapshot()["telemetry"]["positions"]["3"]))
    page = tmp_path / "T2_Page1_Clr1.tif"
    page.write_bytes(b"")
    job = SimpleNamespace(name="T2", pages_per_layer=2, layer_count=2, complete=True,
                          pages=(page, page), dir=tmp_path, missing_pages=[])
    plan = dataclasses.replace(
        fast_plan(heater=False), meteor_control=True, meteor_trigger="force_pd",
        pd_park_mm=12.0, n_jet_passes=2, spit_count=0, spit_interval_s=0.0)
    plan = dataclasses.replace(plan, printing=dataclasses.replace(plan.printing, n_layers=2))
    svc = MeteorService(meteor, snapshot_fn=c.snapshot,  # type: ignore[arg-type]
                        plan_fn=lambda: plan, job_fn=lambda: job)
    rc.meteor_exec, rc.meteor_abort = svc.run_step, svc.abort
    try:
        c.arm()
        rc.start(plan)
        assert wait(lambda: rc.snapshot()["state"] in ("done", "fault"), timeout=60), \
            rc.snapshot()
        snap = rc.snapshot()
        assert snap["state"] == "done", (snap.get("reason"), snap.get("step"))
    finally:
        c.stop()
    # every pass fired from the park, stopped: 2 layers x 2 passes
    assert len(meteor.pd_at) == 4
    assert all(abs(p - 12.0) <= PARK_TOL_MM for p in meteor.pd_at)
    # all four pages queued; each pass confirmed its own page
    assert meteor.added["firstpage"] == 1 and meteor.added["lastpage"] == 4
    assert sorted(set(meteor.docs)) == [0, 1, 2, 3]


def test_park_check_waits_for_telemetry_to_catch_up() -> None:
    """The snapshot right after the move can still show the old position (one poll behind):
    the check waits for it rather than refusing a correctly parked printhead."""
    plan = meteor_plan(meteor_trigger="force_pd", pd_park_mm=120.0)
    reads = {"n": 0}

    def snap() -> dict[str, Any]:
        reads["n"] += 1
        pos = 118.0 if reads["n"] < 3 else 120.0  # two stale reads, then arrived
        return {"telemetry": {"positions": {"3": pos}, "referenced": {"3": True},
                              "motion_complete": {"3": True}}}

    c = FakeClient()
    svc = MeteorService(c, snapshot_fn=snap, plan_fn=lambda: plan,  # type: ignore[arg-type]
                        job_fn=lambda: None)
    svc.park_settle_s = 1.0
    out = svc.run_step(trigger_step(120.0))
    assert c.force_pds == 1 and out["park_mm"] == 120.0 and reads["n"] >= 3
