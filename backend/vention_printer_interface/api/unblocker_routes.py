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

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from vention_printer_interface.control.unblocker import Unblocker, UnblockerError, UnblockerProgram
from vention_printer_interface.meteor_remote import MeteorError
from vention_printer_interface.meteor_remote.cfg import (
    MAX_WAVEFORM_SLOT,
    CfgEditError,
    MeteorCfg,
    plan_edit,
)
from vention_printer_interface.meteor_remote.waveform import (
    WaveformSpecs,
    overclock_message,
    slot_limit_hz,
)
from vention_printer_interface.meteor_remote.waveform_library import unblock_slot


class SpecsBody(BaseModel):
    id: str | None = Field(None, pattern=r"^[A-Za-z]{1,4}\d{1,4}$")
    sclk_ns: float | None = None
    max_hz: float | None = None
    source: str = Field("operator", max_length=120)
    head_drop_class: int | None = None


class InstallBody(BaseModel):
    # Either a file from this computer (name + txt [+ plt]) or one from the shared library.
    name: str | None = Field(None, max_length=120)  # the .txt name as picked on the operator's PC
    txt: str | None = Field(None, max_length=4_000_000)
    plt: str | None = Field(None, max_length=200_000)
    library_name: str | None = Field(None, max_length=120)
    slot: int | None = Field(None, ge=1, le=40)  # None = the first free slot


class UnblockBody(BaseModel):
    ink_flowing: bool = False
    park: bool = True  # drive the printhead to the spittoon first


# The one-press recipe (Matt 2026-12-17): binary waveform, ~44 kHz, 5 x 1.4 s bursts, 5 s rests,
# each head at its own drive limit.
UNBLOCK_HZ = 44_000
UNBLOCK_MARGIN = 0.94  # stay ~6 % under the waveform's limit
_SAFE_NAME = re.compile(r"^[\w .()+-]+\.txt$", re.IGNORECASE)
VPI_WAVEFORM_DIR = "VPI waveforms"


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
    cfg_fn: Callable[[], MeteorCfg | None] = lambda: None,
    park_fn: Callable[[], None] = lambda: None,
    library_fn: Callable[[], dict[str, Any] | None] = lambda: None,
    library_status_fn: Callable[[], dict[str, Any] | None] = lambda: None,
    slots_edited_fn: Callable[[], None] = lambda: None,
    restart_fn: Callable[[], Callable[[], None] | None] = lambda: None,
    library_dir_fn: Callable[[], Path | None] = lambda: None,
) -> APIRouter:
    """``library_fn`` installs the shared waveform library (None = no library here);
    ``restart_fn`` returns the MetPrint restart to run before UNBLOCK when VPI added cfg slots
    since MetPrint started (None = not needed / not possible from here)."""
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
        ub = unblock_slot(rep, WaveformSpecs.load(specs_path))
        return {**rep, "library": library_status_fn(), "unblock_slot": ub["slot"] if ub else None}

    @r.get("/waveforms/library")
    def library_files() -> dict[str, Any]:
        """The shared library's waveforms (names only), for the Setup card's picker."""
        d = library_dir_fn()
        return {"files": sorted(f.name for f in d.glob("*.txt")) if d and d.is_dir() else []}

    @r.post("/waveforms/install-library")
    def install_lib() -> dict[str, Any]:
        """Install every waveform in the shared library not already in a Meteor cfg slot."""
        if print_busy_fn():
            raise HTTPException(409, "not while a print is running or paused")
        res = library_fn()
        if res is None:
            raise HTTPException(404, "no waveform library here (shared settings › waveforms), or "
                                     "Meteor's config isn't readable on this computer")
        event_fn("waveform_library", {"installed": res["installed"]})
        return res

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

    @r.post("/waveforms/install")
    def install(body: InstallBody) -> dict[str, Any]:
        """Copy a waveform (+ its .plt palette) next to Meteor's cfg and point a free cfg slot at
        it. Meteor reads slots at start-up, so a new slot needs one MetPrint restart."""
        if print_busy_fn():
            raise HTTPException(409, "not while a print is running or paused")
        c = cfg_fn()
        if c is None:
            raise HTTPException(404, "Meteor's config isn't readable on this computer — load "
                                     "waveforms from the operator on the Meteor PC")
        name = body.library_name or body.name or ""
        if not _SAFE_NAME.match(name) or ".." in name:
            raise HTTPException(400, "pick the waveform's .txt file (a plain file name)")
        txt, plt = body.txt, body.plt
        if body.library_name:
            lib = library_dir_fn()
            src = lib / name if lib else None
            if src is None or not src.is_file():
                raise HTTPException(404, f"{name} isn't in the shared waveform library")
            txt = src.read_text(errors="replace")
            plt = (src.with_suffix(".plt").read_text(errors="replace")
                   if src.with_suffix(".plt").is_file() else None)
        if txt is None:
            raise HTTPException(400, "send the waveform's .txt (or pick one from the library)")
        folder = c.path.parent / VPI_WAVEFORM_DIR
        dest = folder / name
        slots = c.waveforms()
        for idx, wf in slots.items():
            if Path(wf) == dest:
                return {"slot": idx, "path": str(dest), "restart_required": False}
        if body.slot is not None:
            if body.slot in slots:
                raise HTTPException(409, f"slot {body.slot} is already used by "
                                         f"{Path(slots[body.slot]).name} — pick an empty slot")
            free: int | None = body.slot
        else:
            free = next((i for i in range(1, MAX_WAVEFORM_SLOT + 1) if i not in slots), None)
        if free is None:
            raise HTTPException(409, f"all {MAX_WAVEFORM_SLOT} waveform slots are in use")
        folder.mkdir(parents=True, exist_ok=True)
        dest.write_text(txt)
        if plt is not None:
            dest.with_suffix(".plt").write_text(plt)
        try:
            backup = c.edit(plan_edit(c, {"waveform_slots": {str(free): str(dest)}}))
        except (CfgEditError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        slots_edited_fn()
        event_fn("waveform_install", {"slot": free, "name": name})
        return {"slot": free, "path": str(dest), "restart_required": True, "backup": str(backup)}

    @r.post("/unblock")
    def unblock(body: UnblockBody) -> dict[str, Any]:
        """One press: park over the spittoon, then 5 bursts on the binary waveform at ~44 kHz
        with each head at its own drive limit; everything is put back afterwards."""
        u = unblocker()
        if print_busy_fn():
            raise HTTPException(409, "not while a print is running or paused")
        if not body.ink_flowing:
            raise HTTPException(400, "confirm the ink supply is on and flowing: the head is "
                                     "cooled by the ink, and firing it dry overheats it")
        rep = report_fn()
        binary = unblock_slot(rep or {}, WaveformSpecs.load(specs_path))
        if binary is None or not binary.get("max_hz"):
            raise HTTPException(409, "no binary (2-level) waveform loaded yet — use Load "
                                     "waveform… or Install library (Meteor › Nozzles)")
        hz = min(UNBLOCK_HZ, int(binary["max_hz"] * UNBLOCK_MARGIN // 100 * 100))
        prog = UnblockerProgram(slot=binary["slot"], freq_hz=hz, burst_s=1.4, rest_s=5.0,
                                bursts=5, voltage=None, max_hz=binary["max_hz"],
                                max_voltage=True)
        try:
            u.check(prog)
            if body.park:
                park_fn()
            st = u.start(prog, before=restart_fn())
        except UnblockerError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        event_fn("unblock", {"slot": prog.slot, "freq_hz": hz, "waveform": binary.get("id")})
        return {**st, "waveform": binary.get("id") or binary.get("name")}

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
