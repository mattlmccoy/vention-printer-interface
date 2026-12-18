"""Waveform inspector + Unblocker routes (Matt 2026-12-17).

- GET  /api/meteor/waveforms         every cfg waveform slot, inspected (levels, drop size, clock,
                                     highest frequency) + the base spit frequency against the print
                                     waveform's limit
- PUT  /api/meteor/waveform-specs    enter a waveform's clock period (or highest frequency) / the
                                     head's drop size, into the LOCAL registry (never the repo)
- GET  /api/meteor/unblocker         status, incl. voltages saved but not yet restored
- POST /api/meteor/unblocker/start   run a burst program (refuses overclock; asks for the ink check)
- POST /api/meteor/unblocker/stop    end after the current burst; everything is put back
- POST /api/meteor/unblocker/restore put back voltages a crashed/refused run left saved
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from vention_printer_interface.control.unblocker import Unblocker, UnblockerError, UnblockerProgram
from vention_printer_interface.meteor_remote import MeteorError
from vention_printer_interface.meteor_remote.waveform import (
    WaveformSpecs,
    overclock_message,
    slot_limit_hz,
)


class SpecsBody(BaseModel):
    id: str | None = Field(None, pattern=r"^[A-Za-z]{1,4}\d{1,4}$")
    sclk_ns: float | None = None
    max_hz: float | None = None
    source: str = Field("operator", max_length=120)
    head_drop_class: int | None = None


class UnblockerBody(BaseModel):
    slot: int = Field(0, ge=0, le=100)
    freq_hz: int = Field(..., ge=82, le=100_000)
    burst_s: float = Field(1.4, gt=0, le=10)
    rest_s: float = Field(5.0, ge=0, le=120)
    bursts: int = Field(5, ge=1, le=50)
    voltage: float | None = Field(None, ge=10, le=40)
    ink_flowing: bool = False


def overclock_guard(freq_hz: float, max_hz: float | None, confirmed: bool) -> None:
    """409 with the reason spelled out unless the operator confirmed running above the limit."""
    msg = overclock_message(freq_hz, max_hz)
    if msg and not confirmed:
        raise HTTPException(409, {"overclock": True, "message": msg, "freq_hz": freq_hz,
                                  "max_hz": max_hz})


def build_unblocker_router(
    report_fn: Callable[[], dict[str, Any] | None],
    specs_path: Path,
    unblocker_fn: Callable[[], Unblocker | None],
    print_busy_fn: Callable[[], bool],
    event_fn: Callable[[str, dict[str, Any] | None], None],
) -> APIRouter:
    r = APIRouter(prefix="/api/meteor")

    def unblocker() -> Unblocker:
        u = unblocker_fn()
        if u is None:
            raise HTTPException(409, "Meteor Remote API not configured — start vpi-serve with "
                                     "--meteor-host localhost")
        return u

    @r.get("/waveforms")
    def waveforms() -> dict[str, Any]:
        rep = report_fn()
        if rep is None:
            raise HTTPException(404, "Meteor's config file isn't readable on this computer — open "
                                     "the inspector on the operator running on the Meteor PC")
        return rep

    @r.put("/waveform-specs")
    def put_specs(body: SpecsBody) -> dict[str, Any]:
        specs = WaveformSpecs.load(specs_path)
        try:
            if body.head_drop_class is not None:
                if body.head_drop_class not in (6, 12):
                    raise ValueError("head drop size must be 6 or 12 pL")
                specs.data["head_drop_class"] = body.head_drop_class
            if body.id:
                specs.set_waveform(body.id, sclk_ns=body.sclk_ns, max_hz=body.max_hz,
                                   source=body.source)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        specs.save(specs_path)
        event_fn("waveform_specs", body.model_dump(exclude_none=True))
        return specs.data

    @r.get("/unblocker")
    def status() -> dict[str, Any]:
        return unblocker().status()

    @r.post("/unblocker/start")
    def start(body: UnblockerBody) -> dict[str, Any]:
        u = unblocker()
        if print_busy_fn():
            raise HTTPException(409, "not while a print is running or paused")
        if not body.ink_flowing:
            raise HTTPException(400, "confirm the ink supply is on and flowing: the head is "
                                     "cooled by the ink, and firing it dry overheats it")
        prog = UnblockerProgram(slot=body.slot, freq_hz=body.freq_hz, burst_s=body.burst_s,
                                rest_s=body.rest_s, bursts=body.bursts, voltage=body.voltage,
                                max_hz=slot_limit_hz(report_fn(), body.slot))
        try:
            st = u.start(prog)
        except UnblockerError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        event_fn("unblocker_start", body.model_dump())
        return st

    @r.post("/unblocker/stop")
    def stop() -> dict[str, Any]:
        unblocker().stop()
        event_fn("unblocker_stop", None)
        return unblocker().status()

    @r.post("/unblocker/restore")
    def restore() -> dict[str, Any]:
        u = unblocker()
        if not u.status()["pending_restore"]:
            raise HTTPException(409, "nothing saved to restore")
        try:
            st = u.restore_saved()
        except (MeteorError, OSError, TimeoutError, RuntimeError) as exc:
            raise HTTPException(502, f"voltages not restored: {exc}") from exc
        event_fn("unblocker_restore", None)
        return st

    return r
