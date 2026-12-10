"""Encoder calibration sweep: drive the printhead gantry back and forth while Meteor's encoder and
MachineMotion both watch it, then fit one against the other.

The recoater must be docked at its home position for the whole sweep (checked before every move),
so the printhead gantry has its full travel to itself. MachineMotion's own protection still
applies; this is a second line, not the only one.

Pattern, after moving to the start position:

* for each speed, ``reps`` full passes there and back, dwelling ``dwell_s`` at each end;
* a stepped pass each way at the first speed, stopping ``stops`` times in between. The stops are
  what separate backlash from time lag (at a steady speed they look the same) and pin the error
  along the axis at many places instead of two.

Afterwards the printhead speed and acceleration go back to the print plan's values (every print's
setup sets them again anyway). Cancel takes effect between moves; STOP is still the way to halt the
gantry immediately.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

PRINTHEAD = 3
RECOATER = 4
DOCK_TOL_MM = 2.0
MIN_SPAN_MM = 100.0
SETTLE_OVERHEAD_S = 0.8  # per move: settle polling and the drive's own start/stop


@dataclass(frozen=True)
class SweepPlan:
    from_mm: float
    to_mm: float
    speeds: tuple[float, ...]
    reps: int
    stops: int
    dwell_s: float
    accel: float
    restore_speed: float
    restore_accel: float


@dataclass(frozen=True)
class Leg:
    kind: str  # start | pass | step
    speed: float
    target_mm: float
    dwell_s: float


def plan_legs(p: SweepPlan) -> list[Leg]:
    legs = [Leg("start", p.speeds[0], p.from_mm, p.dwell_s)]
    for v in p.speeds:
        for _ in range(p.reps):
            legs.append(Leg("pass", v, p.to_mm, p.dwell_s))
            legs.append(Leg("pass", v, p.from_mm, p.dwell_s))
    if p.stops > 0:
        v = p.speeds[0]
        step = (p.to_mm - p.from_mm) / (p.stops + 1)
        inner = [p.from_mm + step * (i + 1) for i in range(p.stops)]
        legs += [Leg("step", v, x, p.dwell_s) for x in [*inner, p.to_mm]]
        legs += [Leg("step", v, x, p.dwell_s) for x in [*inner[::-1], p.from_mm]]
    return legs


def estimate_s(p: SweepPlan, start_mm: float | None = None) -> float:
    pos = p.from_mm if start_mm is None else start_mm
    total = 0.0
    for leg in plan_legs(p):
        total += abs(leg.target_mm - pos) / max(leg.speed, 1e-6) + leg.dwell_s + SETTLE_OVERHEAD_S
        pos = leg.target_mm
    return total


def dock_problem(snapshot: dict[str, Any], dock_mm: float, tol: float = DOCK_TOL_MM) -> str | None:
    """Why the recoater doesn't count as docked right now, or None when it does. Docked means at
    the home end of its travel: anywhere from the homing switch (0) up to the print routine's
    recoater home (``dock_mm``) plus ``tol``."""
    tel = snapshot.get("telemetry") or {}
    if (tel.get("referenced") or {}).get(str(RECOATER)) is not True:
        return "the recoater (axis 4) isn't referenced — home it first"
    pos = (tel.get("positions") or {}).get(str(RECOATER))
    if pos is None:
        return "no recoater position reported yet"
    limit = max(dock_mm, 0.0) + tol
    if float(pos) > limit:
        return (f"the recoater is at {float(pos):.1f} mm — dock it at home (0–{limit:.0f} mm) "
                "first")
    if (tel.get("motion_complete") or {}).get(str(RECOATER)) is False:
        return "the recoater is moving"
    return None


def preflight_problems(snapshot: dict[str, Any], *, dock_mm: float, sampler_state: str | None,
                       busy: list[str]) -> list[str]:
    """Everything that must be true before the sweep may move the gantry (empty = go)."""
    problems: list[str] = []
    if snapshot.get("state") != "connected":
        problems.append(f"controller not connected (state={snapshot.get('state')})")
    if not snapshot.get("armed"):
        problems.append("not armed — press ARM first")
    if snapshot.get("read_error"):
        problems.append(f"telemetry read error: {snapshot.get('read_error')}")
    if snapshot.get("fault_reasons"):
        problems.append("controller fault: " + "; ".join(map(str, snapshot["fault_reasons"])))
    tel = snapshot.get("telemetry") or {}
    if (tel.get("referenced") or {}).get(str(PRINTHEAD)) is not True:
        problems.append("the printhead gantry (axis 3) isn't referenced — home it first")
    if tel.get("estop_triggered"):
        problems.append("E-STOP is engaged")
    dp = dock_problem(snapshot, dock_mm)
    if dp:
        problems.append(dp)
    if sampler_state != "sampling":
        problems.append("Meteor's encoder isn't being read — connect to Meteor first"
                        if sampler_state in (None, "waiting", "stopped", "off")
                        else f"Meteor's encoder read is failing ({sampler_state})")
    problems += busy
    return problems


class SweepCancelledError(Exception):
    pass


class SweepStoppedError(RuntimeError):
    pass


@dataclass
class SweepOps:
    """What the sweep needs from the machine (the controller in production, fakes in tests)."""
    move_abs: Callable[[int, float], Any]
    settle: Callable[[int], float]
    set_speed: Callable[[int, float], Any]
    set_accel: Callable[[int, float], Any]
    snapshot: Callable[[], dict[str, Any]]
    set_fast_poll: Callable[[bool], None] = lambda _on: None
    fast_poll_after: Callable[[], bool] = lambda: False
    sleep_until: Callable[[threading.Event, float], bool] = field(
        default=lambda ev, s: ev.wait(s))


class EncoderSweep:
    def __init__(self, ops: SweepOps, plan: SweepPlan, *, dock_mm: float,
                 begin_capture: Callable[[], None], end_capture: Callable[[], Any],
                 analyze: Callable[[Any], dict[str, Any]],
                 on_done: Callable[[Any, dict[str, Any]], str | None] | None = None,
                 on_finish: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._ops, self.plan, self._dock_mm = ops, plan, dock_mm
        self._begin, self._end, self._analyze = begin_capture, end_capture, analyze
        self._on_done, self._on_finish = on_done, on_finish
        self.legs = plan_legs(plan)
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._state = "idle"  # idle | running | analyzing | done | cancelled | error
        self._done = 0
        self._leg: Leg | None = None
        self._error: str | None = None
        self._result: dict[str, Any] | None = None
        self._saved: str | None = None
        self._started = 0.0
        self._ended: float | None = None
        snap = ops.snapshot()
        pos = ((snap.get("telemetry") or {}).get("positions") or {}).get(str(PRINTHEAD))
        self.est_s = estimate_s(plan, None if pos is None else float(pos))

    def start_thread(self) -> None:
        threading.Thread(target=self.run, name="encoder-sweep", daemon=True).start()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def running(self) -> bool:
        return self._state in ("running", "analyzing")

    def run(self) -> None:
        with self._lock:
            self._state, self._started = "running", time.time()
        ops = self._ops
        capturing = False
        try:
            ops.set_fast_poll(True)
            ops.set_accel(PRINTHEAD, self.plan.accel)
            self._begin()
            capturing = True
            speed: float | None = None
            for leg in self.legs:
                if self._cancel.is_set():
                    raise SweepCancelledError
                problem = dock_problem(ops.snapshot(), self._dock_mm)
                if problem:
                    raise SweepStoppedError(f"stopped before moving: {problem}")
                with self._lock:
                    self._leg = leg
                if leg.speed != speed:
                    ops.set_speed(PRINTHEAD, leg.speed)
                    speed = leg.speed
                ops.move_abs(PRINTHEAD, leg.target_mm)
                ops.settle(PRINTHEAD)
                if ops.sleep_until(self._cancel, leg.dwell_s):
                    raise SweepCancelledError
                with self._lock:
                    self._done += 1
            data = self._end()
            capturing = False
            with self._lock:
                self._state, self._leg = "analyzing", None
            result = self._analyze(data)
            saved = self._on_done(data, result) if self._on_done else None
            with self._lock:
                self._result, self._saved, self._state = result, saved, "done"
        except SweepCancelledError:
            with self._lock:
                self._state = "cancelled"
        except Exception as exc:  # noqa: BLE001 - report every failure; the finally restores
            with self._lock:
                self._state, self._error = "error", str(exc) or type(exc).__name__
        finally:
            if capturing:
                try:
                    self._end()
                except Exception:  # noqa: BLE001
                    pass
            for fn in (lambda: ops.set_speed(PRINTHEAD, self.plan.restore_speed),
                       lambda: ops.set_accel(PRINTHEAD, self.plan.restore_accel),
                       lambda: ops.set_fast_poll(ops.fast_poll_after())):
                try:
                    fn()
                except Exception:  # noqa: BLE001 - disarmed / disconnected: nothing to restore
                    pass
            with self._lock:
                self._ended, self._leg = time.time(), None
            if self._on_finish:
                try:
                    self._on_finish(self.snapshot())
                except Exception:  # noqa: BLE001
                    pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            leg = asdict(self._leg) if self._leg else None
            return {
                "state": self._state, "progress": {"done": self._done, "total": len(self.legs)},
                "leg": leg, "plan": asdict(self.plan), "est_s": self.est_s,
                "started_at": self._started or None, "ended_at": self._ended,
                "error": self._error, "result": self._result, "saved": self._saved,
            }
