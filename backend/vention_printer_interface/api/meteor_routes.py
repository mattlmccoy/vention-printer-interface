"""Meteor control page API: manual printhead controls and Meteor setup.

Every route needs a configured MeteorService (``vpi-serve --meteor-host``). Guard rails:
- anything that fires, powers, triggers or reconfigures is refused while a print is RUNNING or
  PAUSED unless the request says ``confirm_during_print`` (and some are refused outright);
- cfg edits (waveforms, base head voltage, tickle frequency) are whitelisted, range-checked,
  backed up, and only take effect after a Meteor restart;
- live calibration (voltage trims, missing nozzles, positions) goes through the Remote API's
  UpdateCalibrationReq, which MetPrint itself persists to its cfg.

The manual spit + telemetry routes live in app.py next to the print routes.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from vention_printer_interface.api.unblocker_routes import overclock_guard
from vention_printer_interface.control.meteor_health import WATCHDOG_MAX_S, MeteorHealth
from vention_printer_interface.control.meteor_outputs import MeteorOutputs
from vention_printer_interface.control.meteor_safety import PARTS, MeteorSafety
from vention_printer_interface.control.meteor_service import METEOR_APPS, MeteorService
from vention_printer_interface.meteor_remote import MeteorError, Operate, Sig
from vention_printer_interface.meteor_remote.cfg import (
    CfgEditError,
    MeteorCfg,
    drive_message,
    plan_edit,
    resolve_cfg_path,
)

CALIBRATION_KEYS = (
    "HeadVoltages", "MissingNozzles", "HeadPositions", "PlanePositions", "ImagePositions",
    "ColourBalances", "StitchBalance", "StitchAdjust",
)
WAVEFORM_ROOTS = (Path(r"C:\Program Files\Meteor Inkjet\Meteor\Config\Waveform"),)


class ConfirmBody(BaseModel):
    confirm_during_print: bool = False


class AutoSpitBody(BaseModel):
    enabled: bool
    interval_s: float
    count: int


class TickleBody(ConfirmBody):
    enabled: bool
    hdc: int = Field(1, ge=1, le=8)


class FrequencyBody(ConfirmBody):
    hz: int = Field(..., ge=82, le=100_000)
    confirm_overclock: bool = False


class PowerBody(BaseModel):
    on: bool
    pcc: int = Field(1, ge=1, le=16)


class QueueBody(ConfirmBody):
    operate: str
    jobid: str = ""


class SafetyBody(BaseModel):
    estop_stops_head: bool


class MuteBody(ConfirmBody):
    pcc: int = Field(1, ge=1, le=16)
    hdc: int = Field(1, ge=1, le=8)
    head: int = Field(1, ge=1, le=4)
    part: str = Field("all", pattern="^(" + "|".join(PARTS) + ")$")
    on: bool


class OutputConfigBody(BaseModel):
    name: str = ""
    rule: str


class OutputSetBody(ConfirmBody):
    on: bool


class ModeBody(BaseModel):
    name: str


class CalibrationBody(ConfirmBody):
    sections: dict[str, Any]


class CfgBody(BaseModel):
    head_drivers: list[dict[str, Any]] | None = None
    waveform_slots: dict[str, str] | None = None
    tickle_freq_hz: int | None = None
    force_immediate_voltage_update: bool | None = None


class RulesBody(BaseModel):
    pause_on_error: bool = False
    temp_limit_c: float | None = Field(None, ge=10.0, le=90.0)


class WatchdogBody(BaseModel):
    enabled: bool
    timeout_s: int = Field(20, ge=1, le=WATCHDOG_MAX_S)


class RestartBody(BaseModel):
    confirm: bool = False
    launch: str | None = None  # start this app if none is running


def build_meteor_router(
    svc_fn: Callable[[], MeteorService | None],
    print_busy_fn: Callable[[], bool],
    event_fn: Callable[[str, dict[str, Any] | None], None],
    cfg_path: Path | None = None,
    health_fn: Callable[[], MeteorHealth | None] = lambda: None,
    safety_fn: Callable[[], MeteorSafety | None] = lambda: None,
    outputs_fn: Callable[[], MeteorOutputs | None] = lambda: None,
    limit_fn: Callable[[], float | None] = lambda: None,  # the print waveform's highest Hz
) -> APIRouter:
    r = APIRouter(prefix="/api/meteor")

    def svc() -> MeteorService:
        s = svc_fn()
        if s is None:
            raise HTTPException(409, "Meteor Remote API not configured — start vpi-serve with "
                                     "--meteor-host localhost")
        return s

    def guard(body: ConfirmBody | None, what: str, never_during_print: bool = False) -> None:
        if not print_busy_fn():
            return
        if never_during_print:
            raise HTTPException(409, f"{what} is not allowed while a print is running or paused")
        if body is None or not body.confirm_during_print:
            raise HTTPException(409, f"a print is in progress — confirm to {what} during it")

    def call(fn: Callable[[], Any]) -> Any:
        try:
            svc().ensure_connected()
            return fn()
        except MeteorError as exc:
            raise HTTPException(502, f"Meteor: {exc}") from exc
        except (OSError, TimeoutError) as exc:
            raise HTTPException(503, f"Meteor unreachable: {exc}") from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    def cfg() -> MeteorCfg:
        s = svc_fn()
        if cfg_path is None and s is not None and not s.is_local:
            # The cfg lookup is THIS machine's; Meteor runs elsewhere, so its cfg is there.
            raise HTTPException(
                404, f"Meteor runs on {s.client.host}, so its config file is on that PC. Change "
                "waveforms and drive voltages from the operator there (or start this one with "
                "--meteor-cfg pointing at a copy of it).")
        p = resolve_cfg_path(cfg_path)
        if p is None:
            raise HTTPException(404, "Meteor config file not found (set VPI_METEOR_CFG)")
        return MeteorCfg.load(p)

    # ---------------------------------------------------------------- read
    @r.get("/overview")
    def overview() -> dict[str, Any]:
        """Everything the control page shows: API info, queue, current job, print mode."""
        s = svc()
        out: dict[str, Any] = {"telemetry": s.telemetry()}
        for key, fn in (
            ("api", lambda: s.client.query_api()),
            ("queue", lambda: s.client.queue()),
            ("current_job", lambda: s.client.current_job_state()),
            ("print_mode", lambda: s.client.get_print_mode()),
        ):
            try:
                out[key] = fn()
            except (MeteorError, OSError, TimeoutError) as exc:
                out[key] = {"error": str(exc)}
        return out

    @r.get("/calibration")
    def get_calibration() -> dict[str, Any]:
        return call(lambda: svc().client.get_calibration())  # type: ignore[no-any-return]

    @r.get("/config")
    def get_config() -> dict[str, Any]:
        return {**cfg().summary(), "editable": not print_busy_fn()}

    @r.get("/waveform-files")
    def waveform_files() -> dict[str, Any]:
        """Candidate waveform .txt files: the Meteor library for this head type plus the folders
        that already hold configured waveforms."""
        c = cfg()
        dirs: set[Path] = set()
        for w in c.waveforms().values():
            p = Path(w)
            if p.is_absolute():
                dirs.add(p.parent)
        fam = "Xaar" if c.head_type.startswith("Xaar") else ""
        for root in WAVEFORM_ROOTS:
            if fam and (root / fam).is_dir():
                dirs.update(d for d in (root / fam).rglob("*") if d.is_dir())
        files = sorted({str(f) for d in dirs if d.is_dir() for f in d.glob("*.txt")})
        return {"files": files[:500]}

    # ---------------------------------------------------------------- head health + swaths
    def health() -> MeteorHealth:
        svc()
        h = health_fn()
        if h is None:
            raise HTTPException(409, "head health monitor not running")
        return h

    # ---------------------------------------------------------------- mute + e-stop
    def safety() -> MeteorSafety:
        s = safety_fn()
        if s is None:
            raise HTTPException(409, "head safety not available (no Meteor connection)")
        return s

    # ---------------------------------------------------------------- spare outputs
    def outputs() -> MeteorOutputs:
        o = outputs_fn()
        if o is None:
            raise HTTPException(409, "outputs not available (no Meteor connection)")
        return o

    @r.get("/outputs")
    def get_outputs() -> dict[str, Any]:
        """The PCC's four spare outputs: name, rule and the state VPI last set."""
        return outputs().snapshot()

    @r.put("/outputs/{n}")
    def put_output(n: int, body: OutputConfigBody) -> dict[str, Any]:
        try:
            outputs().configure(n, name=body.name, rule=body.rule)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        event_fn("meteor_output_config", {"output": n, "name": body.name, "rule": body.rule})
        return outputs().snapshot()

    @r.post("/outputs/{n}/set")
    def set_output(n: int, body: OutputSetBody) -> dict[str, Any]:
        guard(body, f"switch output {n}")
        o = outputs()
        try:
            call(lambda: o.set_manual(n, body.on))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return o.snapshot()

    @r.get("/safety")
    def get_safety() -> dict[str, Any]:
        """Muted head parts (as set by VPI) and whether E-STOP also stops the heads."""
        return safety().snapshot()

    @r.put("/safety")
    def put_safety(body: SafetyBody) -> dict[str, Any]:
        safety().set_settings(body.estop_stops_head)
        event_fn("meteor_safety", {"estop_stops_head": body.estop_stops_head})
        return safety().snapshot()

    @r.post("/mute")
    def mute(body: MuteBody) -> dict[str, Any]:
        """Force white (blank) one head part, or clear it. Works mid-print, with confirmation."""
        guard(body, ("mute" if body.on else "unmute") + " the head")
        s = safety()
        try:
            call(lambda: s.set_mute(body.pcc, body.hdc, body.head, body.part, body.on))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return s.snapshot()

    @r.post("/unmute-all")
    def unmute_all(body: ConfirmBody | None = None) -> dict[str, Any]:
        guard(body, "unmute the heads")
        s = safety()
        call(s.unmute_all)
        return s.snapshot()

    @r.get("/health")
    def get_health() -> dict[str, Any]:
        """Head temperatures (60 min), heads + serials, PrintEngine errors with what VPI did,
        pause rules and the head-power watchdog."""
        return health().snapshot()

    @r.put("/health/rules")
    def put_rules(body: RulesBody) -> dict[str, Any]:
        h = health()
        try:
            h.set_rules(body.pause_on_error, body.temp_limit_c)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return h.snapshot()

    @r.put("/watchdog")
    def put_watchdog(body: WatchdogBody) -> dict[str, Any]:
        """Arm (heads power off unless renewed within timeout_s) or disarm the watchdog."""
        h = health()
        call(lambda: h.set_watchdog(body.enabled, body.timeout_s))
        return h.snapshot()

    @r.post("/health/rediscover")
    def rediscover() -> dict[str, Any]:
        h = health()
        h.rediscover()
        return h.snapshot()

    @r.get("/swaths")
    def swaths() -> dict[str, Any]:
        """The current job's swaths, the encoder and recent job events (read only)."""
        return call(lambda: svc().live_swaths())  # type: ignore[no-any-return]

    # ---------------------------------------------------------------- manual controls
    @r.get("/auto-spit")
    def auto_spit_get() -> dict[str, Any]:
        return svc().auto_spit_state()

    @r.put("/auto-spit")
    def auto_spit_put(body: AutoSpitBody) -> dict[str, Any]:
        """Idle auto-spit: while parked over the spittoon and no print runs, spit ``count`` per
        nozzle every ``interval_s``. Interlocked like a manual spit; never moves the head."""
        try:
            st = svc().configure_auto_spit(enabled=body.enabled, interval_s=body.interval_s,
                                           count=body.count)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        event_fn("meteor_auto_spit", {"enabled": body.enabled, "interval_s": body.interval_s,
                                      "count": body.count})
        return st

    @r.post("/tickle")
    def tickle(body: TickleBody) -> dict[str, Any]:
        guard(body, "change idle tickle")
        res = call(lambda: svc().client.set_idle_tickle(body.enabled, 0, body.hdc))
        event_fn("meteor_tickle", {"enabled": body.enabled, "hdc": body.hdc})
        return {"ok": True, "result": res}

    @r.post("/tickle-frequency")
    def tickle_frequency(body: FrequencyBody) -> dict[str, Any]:
        guard(body, "change the spit/tickle frequency")
        overclock_guard(body.hz, limit_fn(), body.confirm_overclock)
        res = call(lambda: svc().set_frequency(body.hz))
        event_fn("meteor_tickle_frequency", {"hz": body.hz})
        return {"ok": True, "result": res,
                "note": "live until Meteor restarts; save it in Setup to keep it"}

    @r.post("/head-power")
    def head_power(body: PowerBody) -> dict[str, Any]:
        guard(None, "switch head power", never_during_print=True)
        res = call(lambda: svc().client.head_power(body.on, body.pcc, 0))
        event_fn("meteor_head_power", {"on": body.on, "pcc": body.pcc})
        return {"ok": True, "result": res}

    @r.post("/force-pd")
    def force_pd() -> dict[str, Any]:
        """Test trigger: one software product detect. The next queued page prints on the next
        printhead pass, so this is for bench tests only."""
        guard(None, "fire a test trigger", never_during_print=True)
        res = call(lambda: svc().client.set_signal(Sig.FORCEPD, 0, 0, 0))
        event_fn("meteor_force_pd", None)
        return {"ok": True, "result": res}

    @r.post("/queue")
    def queue_op(body: QueueBody) -> dict[str, Any]:
        try:
            op = Operate(body.operate)
        except ValueError as exc:
            raise HTTPException(400, f"operate must be one of {[o.value for o in Operate]}") \
                from exc
        if op in (Operate.start, Operate.delete, Operate.skipdocmode0, Operate.skipdocmode1):
            guard(body, f"{op.value} the Meteor queue", never_during_print=True)
        else:  # stop / pause / unpause are safety actions: allowed with confirmation
            guard(body, f"{op.value} the Meteor queue")
        if op == Operate.delete and not body.jobid:
            raise HTTPException(400, "jobid required to delete")
        res = call(lambda: svc().client.operate(op, body.jobid))
        event_fn("meteor_queue", {"operate": op.value, "jobid": body.jobid})
        return {"ok": True, "result": res}

    @r.post("/print-mode")
    def select_mode(body: ModeBody) -> dict[str, Any]:
        guard(None, "change the print mode", never_during_print=True)
        res = call(lambda: svc().client.select_print_mode(body.name))
        event_fn("meteor_print_mode", {"name": body.name})
        return {"ok": True, "result": res}

    # ---------------------------------------------------------------- live calibration
    def check_live_voltages(hv: Any) -> None:
        """Refuse live head voltages ("Vi,off1,off2,off3,off4,...") that would take an ASIC past
        the head's drive limit, counting the ASIC trims saved in the cfg. Skipped when this PC
        can't read Meteor's cfg (the limit depends on its head type)."""
        if not isinstance(hv, dict):
            return
        try:
            c = cfg()
        except HTTPException:
            return
        for pcc, hdcs in hv.items():
            if not isinstance(hdcs, dict):
                continue
            for hdc, raw in hdcs.items():
                try:
                    vals = [float(x) for x in str(raw).split(",") if x.strip()]
                    p, h = int(pcc), int(hdc)
                except ValueError:
                    continue
                if not vals:
                    continue
                drive = c.drive_check(p, h, vals[0], offsets=vals[1:5] or None)
                if drive["over"]:
                    raise HTTPException(400, drive_message(p, h, vals[0], drive))

    @r.put("/calibration")
    def put_calibration(body: CalibrationBody) -> dict[str, Any]:
        """UpdateCalibrationReq: live voltage trims / missing nozzles / positions. Meteor
        persists them to its cfg; it answers CommandUnavailable while its Setup window is open."""
        bad = sorted(set(body.sections) - set(CALIBRATION_KEYS))
        if bad or not body.sections:
            raise HTTPException(400, f"sections must be among {CALIBRATION_KEYS} (got {bad})")
        check_live_voltages(body.sections.get("HeadVoltages"))
        guard(body, "change calibration")
        res = call(lambda: svc().client.update_calibration(**body.sections))
        event_fn("meteor_calibration", {"sections": sorted(body.sections)})
        return {"ok": True, "result": res, "calibration": get_calibration()}

    # ---------------------------------------------------------------- cfg (restart required)
    @r.put("/config")
    def put_config(body: CfgBody) -> dict[str, Any]:
        guard(None, "edit the Meteor config", never_during_print=True)
        c = cfg()
        try:
            changes = plan_edit(c, body.model_dump(exclude_none=True))
        except (CfgEditError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc
        backup = c.edit(changes)
        event_fn("meteor_cfg_edit", {"changes": [f"[{s}] {k} = {v}" for s, k, v in changes],
                                     "backup": str(backup)})
        return {**c.summary(), "backup": str(backup), "restart_required": True,
                "changes": [{"section": s, "key": k, "value": v} for s, k, v in changes]}

    @r.post("/restart")
    def restart(body: RestartBody) -> dict[str, Any]:
        guard(None, "restart Meteor", never_during_print=True)
        if not body.confirm:
            raise HTTPException(409, "confirm the Meteor restart")
        s = svc()
        try:
            if body.launch:
                if body.launch not in METEOR_APPS:
                    raise HTTPException(400, f"launch must be one of {METEOR_APPS}")
                res = s.launch_app(body.launch)
            else:
                res = s.restart_app()
        except MeteorError as exc:
            raise HTTPException(409, f"Meteor refused to shut down: {exc}") from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        event_fn("meteor_restart", res)
        return res

    return r
