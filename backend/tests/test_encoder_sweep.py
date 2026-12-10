"""The encoder calibration sweep: its pattern, its safety checks, and how it ends."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.encoder_sweep import (
    EncoderSweep,
    SweepOps,
    SweepPlan,
    dock_problem,
    estimate_s,
    plan_legs,
    preflight_problems,
)


def plan(**over: Any) -> SweepPlan:
    base: dict[str, Any] = dict(from_mm=25.0, to_mm=825.0, speeds=(100.0, 50.0), reps=2, stops=3,
                                dwell_s=0.5, accel=500.0, restore_speed=100.0, restore_accel=500.0)
    return SweepPlan(**{**base, **over})


def snap(*, rec_pos: float = 5.0, rec_ref: bool = True, rec_done: bool = True, head: float = 300.0,
         **top: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "state": "connected", "armed": True, "read_error": None, "fault_reasons": [],
        "telemetry": {"positions": {"3": head, "4": rec_pos},
                      "referenced": {"3": True, "4": rec_ref},
                      "motion_complete": {"3": True, "4": rec_done}, "estop_triggered": False},
    }
    s.update(top)
    return s


def test_pattern() -> None:
    legs = plan_legs(plan())
    assert legs[0].kind == "start" and legs[0].target_mm == 25.0
    passes = [leg for leg in legs if leg.kind == "pass"]
    assert len(passes) == 2 * 2 * 2  # speeds x reps x (there, back)
    assert [leg.speed for leg in passes] == [100.0] * 4 + [50.0] * 4
    assert [leg.target_mm for leg in passes[:2]] == [825.0, 25.0]
    steps = [leg.target_mm for leg in legs if leg.kind == "step"]
    assert steps == [225.0, 425.0, 625.0, 825.0, 625.0, 425.0, 225.0, 25.0]
    assert all(leg.speed == 100.0 for leg in legs if leg.kind == "step")
    assert [leg.kind for leg in plan_legs(plan(stops=0))].count("step") == 0


def test_estimate() -> None:
    p = plan(speeds=(100.0,), reps=1, stops=0, dwell_s=0.0)
    # from 25: start (0 mm), there and back 800 mm each at 100 mm/s, plus settle overhead x3
    assert estimate_s(p) == pytest.approx(16 + 3 * 0.8)
    assert estimate_s(p, start_mm=125.0) == pytest.approx(17 + 3 * 0.8)


def test_dock_check() -> None:
    assert dock_problem(snap(), 5.0) is None
    assert dock_problem(snap(rec_pos=6.9), 5.0) is None  # within 2 mm of the print home
    assert dock_problem(snap(rec_pos=0.0), 5.0) is None  # on the homing switch
    assert dock_problem(snap(rec_pos=-4.6), 5.0) is None
    assert "dock it at home (0–7 mm)" in (dock_problem(snap(rec_pos=7.5), 5.0) or "")
    assert "dock it at home" in (dock_problem(snap(rec_pos=350.0), 5.0) or "")
    assert "isn't referenced" in (dock_problem(snap(rec_ref=False), 5.0) or "")
    assert "moving" in (dock_problem(snap(rec_done=False), 5.0) or "")
    assert "no recoater position" in (dock_problem({"telemetry": {"referenced": {"4": True}}}, 5.0)
                                      or "")


def test_preflight_lists_every_reason() -> None:
    assert preflight_problems(snap(), dock_mm=5.0, sampler_state="sampling", busy=[]) == []
    bad = snap(state="disconnected", armed=False, read_error="timeout", fault_reasons=["drive"],
               rec_pos=400.0)
    bad["telemetry"]["referenced"]["3"] = False
    bad["telemetry"]["estop_triggered"] = True
    p = " | ".join(preflight_problems(bad, dock_mm=5.0, sampler_state="waiting",
                                      busy=["a print is running"]))
    for want in ("not connected", "not armed", "read error", "fault", "axis 3", "E-STOP",
                 "dock it at home", "connect to Meteor", "a print is running"):
        assert want in p
    assert "failing" in preflight_problems(snap(), dock_mm=5.0, sampler_state="error", busy=[])[0]


class Machine:
    """Instant fake: every move arrives at once; records what the sweep asked for."""

    def __init__(self) -> None:
        self.head, self.rec = 300.0, 5.0
        self.calls: list[tuple[str, Any, ...]] = []
        self.fail_on_move: int | None = None
        self.move_rec_at: int | None = None
        self.moves = 0
        self.capturing = False
        self.cancel_after: int | None = None
        self.sweep: EncoderSweep | None = None

    def ops(self) -> SweepOps:
        def move(axis: int, mm: float) -> None:
            self.moves += 1
            if self.fail_on_move == self.moves:
                raise RuntimeError("drive fault")
            if self.move_rec_at == self.moves:
                self.rec = 200.0  # someone moved the recoater
            self.calls.append(("move", axis, mm))
            self.head = mm
            if self.cancel_after == self.moves and self.sweep:
                self.sweep.cancel()

        return SweepOps(
            move_abs=move, settle=lambda axis: self.head,
            set_speed=lambda a, v: self.calls.append(("speed", a, v)),
            set_accel=lambda a, v: self.calls.append(("accel", a, v)),
            snapshot=lambda: snap(head=self.head, rec_pos=self.rec),
            set_fast_poll=lambda on: self.calls.append(("fast", on)),
            fast_poll_after=lambda: False,
            sleep_until=lambda ev, s: ev.is_set(),
        )

    def make(self, p: SweepPlan) -> EncoderSweep:
        def begin() -> None:
            self.capturing = True

        def end() -> Any:
            self.capturing = False
            return ("enc", "gan")

        sw = EncoderSweep(self.ops(), p, dock_mm=5.0, begin_capture=begin, end_capture=end,
                          analyze=lambda data: {"status": "ok", "summary": {"data": data}},
                          on_done=lambda data, res: "20261209_190000")
        self.sweep = sw
        return sw


def test_runs_the_pattern_and_restores() -> None:
    m = Machine()
    p = plan(speeds=(120.0, 60.0), restore_speed=100.0, restore_accel=450.0, accel=500.0)
    sw = m.make(p)
    sw.run()
    s = sw.snapshot()
    assert s["state"] == "done" and s["saved"] == "20261209_190000"
    assert s["progress"] == {"done": len(plan_legs(p)), "total": len(plan_legs(p))}
    assert s["result"]["summary"]["data"] == ("enc", "gan")
    moves = [c for c in m.calls if c[0] == "move"]
    assert all(c[1] == 3 for c in moves)  # only the printhead gantry ever moves
    assert [c[2] for c in moves] == [leg.target_mm for leg in plan_legs(p)]
    speeds = [c[2] for c in m.calls if c[0] == "speed"]
    assert speeds == [120.0, 60.0, 120.0, 100.0]  # set only on change, then restored
    assert m.calls[0] == ("fast", True) and m.calls[-1] == ("fast", False)
    assert ("accel", 3, 500.0) in m.calls and m.calls[-2] == ("accel", 3, 450.0)
    assert not m.capturing


def test_stops_when_the_recoater_leaves_home() -> None:
    m = Machine()
    m.move_rec_at = 3
    sw = m.make(plan())
    sw.run()
    s = sw.snapshot()
    assert s["state"] == "error" and "stopped before moving" in s["error"]
    assert m.moves == 3  # nothing moved after the recoater left
    assert ("speed", 3, 100.0) == [c for c in m.calls if c[0] == "speed"][-1]  # restored
    assert m.calls[-1] == ("fast", False) and not m.capturing


def test_cancel_between_moves() -> None:
    m = Machine()
    m.cancel_after = 2
    sw = m.make(plan())
    sw.run()
    assert sw.snapshot()["state"] == "cancelled" and m.moves == 2
    assert not m.capturing and m.calls[-1] == ("fast", False)


def test_a_failed_move_is_reported_and_restored() -> None:
    m = Machine()
    m.fail_on_move = 4
    sw = m.make(plan())
    sw.run()
    s = sw.snapshot()
    assert s["state"] == "error" and s["error"] == "drive fault"
    assert [c for c in m.calls if c[0] == "speed"][-1] == ("speed", 3, 100.0)


def test_running_flag_and_thread() -> None:
    m = Machine()
    gate = threading.Event()
    sw = m.make(plan(stops=0, reps=1, speeds=(100.0,)))
    ops = sw._ops  # noqa: SLF001 - hold the first dwell open to see it running
    ops.sleep_until = lambda ev, s: (gate.wait(5), ev.is_set())[1]
    sw.start_thread()
    for _ in range(200):
        if sw.running:
            break
        threading.Event().wait(0.01)
    assert sw.running and sw.snapshot()["state"] == "running"
    gate.set()
    for _ in range(500):
        if not sw.running:
            break
        threading.Event().wait(0.01)
    assert sw.snapshot()["state"] == "done"


# ------------------------------------------------------------------------------ through the API
@pytest.fixture()
def api(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05)
    with TestClient(app) as c:
        yield c


def test_api_status_and_refusals(api: TestClient) -> None:
    st = api.get("/api/encoder/sweep").json()
    assert st["sweep"] is None and st["dock_mm"] == 5.0
    d = st["defaults"]
    assert d["from_mm"] == 25.0 and d["to_mm"] == 880.0 and d["speeds"] == [100.0, 50.0]
    assert d["est_s"] > 0
    assert any("not connected" in p for p in st["problems"])
    assert any("Meteor" in p for p in st["problems"])
    r = api.post("/api/encoder/sweep", json={})
    assert r.status_code == 409 and "cannot sweep" in r.json()["detail"]
    assert api.post("/api/encoder/sweep/cancel").status_code == 409
    bad = api.post("/api/encoder/calibration", json={"source": "sweep"})
    assert bad.status_code == 409 and "no finished calibration sweep" in bad.json()["detail"]
    assert api.post("/api/encoder/sweep", json={"reps": 9}).status_code == 422
