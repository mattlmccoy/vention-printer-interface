"""Operator-side owner of the Meteor Remote API connection.

One ``MeteorService`` per operator process:
- executes the compiled Meteor step kinds for ``PrintController`` (``run_step``, on its worker
  thread, never the poll thread);
- performs every spit, automatic or manual, through ONE position interlock: the printhead axis
  must be reported at the spittoon (the plan's purge position) and stationary, otherwise
  ``SpitInterlockError`` and nothing fires;
- holds a manual spit requested mid-print until the head next stops over the spittoon
  (``queue_spit``), so the operator never has to stop the print to clear nozzles;
- cleans up the Meteor job on abort / fault (``abort``).

Only this process talks to MetPrint/MetIndustrial. MetPrint withholds downlink events until each
one is acknowledged, so two clients competing for the downlink port would lose events.
"""

from __future__ import annotations

import json
import logging
import math
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vention_printer_interface.control.meteor import MeteorStatus
from vention_printer_interface.control.meteor_remote_adapter import RemoteApiMeteorAdapter
from vention_printer_interface.control.print_settings import (
    PRINTHEAD,
    RETURN_TRIGGER_LABEL,
    PrintSettings,
    Step,
    interlayer_spits,
    purge_position,
)
from vention_printer_interface.jobs.store import JobInfo
from vention_printer_interface.meteor_remote import (
    MeteorClient,
    MeteorError,
    SpitInterlockError,
    SpitPolicy,
    SpitRecord,
    SpitScheduler,
)
from vention_printer_interface.meteor_remote.client import is_benign_error

log = logging.getLogger(__name__)

DEFAULT_MANUAL_SPIT_COUNT = 200
SPIT_TOLERANCE_MM = 2.0
# A software product detect fires only with the printhead stopped this close to its park: the
# image is counted from there, so this bounds how far a pass can land from where it should.
PARK_TOL_MM = 0.25
PARK_SETTLE_S = 2.0  # telemetry can trail the move by a poll: wait this long before refusing
METEOR_APPS = ("MetIndustrial.exe", "MetPrint.exe")
DEFAULT_APP_DIR = Path(r"C:\Program Files\Meteor Inkjet\Meteor\DFE\MetPrint")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _field(msg: dict[str, Any] | None, name: str) -> Any:
    """A message field by name, ignoring case (Meteor's JSON casing varies by message)."""
    for k, v in (msg or {}).items():
        if k.lower() == name:
            return v
    return None


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _flag(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "yes")


def normalize_swath(index: int, raw: dict[str, Any]) -> dict[str, Any]:
    """One MetIndustrialSwathDetailsAckData entry -> snake_case, typed (all positions in px).
    ``state``: printed / loaded (sent to the hardware, printing) / waiting."""
    printed, loaded = _flag(_field(raw, "swathprinted")), _flag(_field(raw, "swathloaded"))
    return {
        "index": index + 1,
        "reverse": _flag(_field(raw, "isreverse")),
        "y_px": _num(_field(raw, "yprintposition")),
        "start_px": _num(_field(raw, "swathstartpx")),
        "length_px": _num(_field(raw, "swathlengthpx")),
        "loaded": loaded,
        "printed": printed,
        "state": "printed" if printed else "loaded" if loaded else "waiting",
    }


class MeteorService:
    def __init__(
        self,
        client: MeteorClient,
        *,
        snapshot_fn: Callable[[], dict[str, Any]],
        plan_fn: Callable[[], PrintSettings],
        job_fn: Callable[[], JobInfo | None],
        tolerance_mm: float = SPIT_TOLERANCE_MM,
        base_freq_hz: int | None = None,
        path_map: tuple[str, str] | None = None,
        hotfolder_roots_fn: Callable[[], list[Path]] | None = None,
    ) -> None:
        self.client = client
        self.adapter = RemoteApiMeteorAdapter(
            client, path_map=path_map, hotfolder_roots_fn=hotfolder_roots_fn)
        self._snapshot_fn, self._plan_fn, self._job_fn = snapshot_fn, plan_fn, job_fn
        self.tolerance_mm = tolerance_mm
        self.park_settle_s = PARK_SETTLE_S  # how long a software PD waits for telemetry to settle
        self._lock = threading.Lock()  # serializes spits (manual vs scheduled)
        # Page loads fire several requests at once; without this each opened its own uplink
        # (seen live: 4 connects in one instant, MetIndustrial kept one).
        self._connect_lock = threading.Lock()
        self.pending_spit: int | None = None
        self.spits: deque[SpitRecord] = deque(maxlen=200)
        self._connected = False
        # The spit/tickle frequency to return to after a spit or clean at another frequency:
        # the cfg's TickleFreqHz, updated whenever the operator sets the frequency.
        self.base_freq_hz = base_freq_hz
        self._clean: dict[str, Any] | None = None
        self._clean_cancel = threading.Event()
        # Idle auto-spit: keep the nozzles wet while the head sits parked over the spittoon and no
        # print runs. Off by default; the operator wires print_active_fn and the 1 s ticker.
        self.auto_spit: dict[str, Any] = {"enabled": False, "interval_s": 30.0, "count": 200}
        self._auto_last: float | None = None  # monotonic time of the last auto spit
        self._auto_waiting = "off"
        self.print_active_fn: Callable[[], bool] = lambda: False
        # Latest head temperatures ("pcc:hdc:head" -> °C) from MeteorHealth's 5 s poll; the
        # operator wires it. Logged with every jet pass (crosstalk hunt, 2026-12-22).
        self.head_temps_fn: Callable[[], dict[str, float]] = lambda: {}
        # The Unblocker owns the nozzles while it runs: no other spit or clean may interleave.
        self.unblocking = False
        # Interlayer spits during a print (lab 2026-12-15): between "trigger page" and the page
        # confirmed the head must not spit; _arm_lock lets an in-flight spit finish before arming.
        self.page_armed = False
        self._arm_lock = threading.Lock()
        # Nozzle maintenance in progress: hands near the head, never spit (wired by the app)
        self.hold_spits_fn: Callable[[], bool] = lambda: False
        self._inter_last: float | None = None
        self._auto_path: Path | None = None
        self._auto_stop = threading.Event()
        # Called with (cad_layer, MetIndustrialSwathDetailsAck) after each confirmed layer, so
        # the run keeps Meteor's swath list for the print check. Never faults the print.
        self.swath_sink: Callable[[int, dict[str, Any]], None] | None = None
        # Jobs MetIndustrial refused swath details for (not a scanning job): it logs every refusal,
        # so ask once per job and reuse the answer — per confirmed page and per Live tab poll.
        self._swath_refused: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ connection
    @property
    def connected(self) -> bool:
        """Already connected to Meteor (no attempt is made here)."""
        return self._connected

    def ensure_connected(self) -> None:
        """Connect lazily (uplink + downlink listener). The uplink reconnects on its own after;
        this only matters for the first contact or after MetPrint was started late."""
        with self._connect_lock:
            if not self._connected:
                self.client.connect()
                self._connected = True

    def status(self, job: JobInfo | None) -> MeteorStatus:
        try:
            self.ensure_connected()
        except OSError as exc:
            return MeteorStatus("remote_api", False, False, job.name if job else None, 0, 0,
                                f"MetPrint Remote API unreachable at {self.client.host}: {exc}")
        return self.adapter.status(job)

    # ------------------------------------------------------------------ interlock + spit
    def spittoon_mm(self, plan: PrintSettings | None = None) -> float:
        return purge_position(plan or self._plan_fn())

    def printhead_position(self, homed: bool = True) -> float:
        """The printhead axis position, but only when it is known AND stationary, and (``homed``)
        homed since power-on: unhomed incremental drives read ~0 wherever the head really is
        (lab 2026-12-17: it read as the spittoon at 250 mm and auto-spit fired)."""
        tel = (self._snapshot_fn() or {}).get("telemetry") or {}
        pos = (tel.get("positions") or {}).get(str(PRINTHEAD))
        if not isinstance(pos, int | float):
            raise SpitInterlockError("printhead position unknown — connect the controller first")
        if homed and (tel.get("referenced") or {}).get(str(PRINTHEAD)) is False:
            raise SpitInterlockError("printhead not homed since power-on — home it first "
                                     "(its reading isn't its real position)")
        complete = (tel.get("motion_complete") or {}).get(str(PRINTHEAD))
        if complete is False:
            raise SpitInterlockError("printhead is moving — wait until it stops over the spittoon")
        return float(pos)

    def _position_fn(self, attested: bool, homed: bool = True) -> Callable[[], float]:
        """Interlock position source. ``attested`` = the operator confirmed by eye that the head is
        over the spittoon; it only stands in when NO position is available (controller not
        connected). A real position always wins, so a head reported away is still refused.
        ``homed`` False: the homing check is skipped (jet-anywhere only logs the position; a print
        homed the printhead in its own setup)."""
        def pos() -> float:
            try:
                return self.printhead_position(homed=homed)
            except SpitInterlockError as exc:
                if attested and "unknown" in str(exc):
                    return self.spittoon_mm()
                raise
        return pos

    def check_over_spittoon(self) -> float:
        """The homed printhead's position if it is stopped over the spittoon; SpitInterlockError
        otherwise (the same test every spit makes, for callers that must check BEFORE changing
        anything)."""
        pos = self.printhead_position(homed=True)
        spittoon = self.spittoon_mm()
        if abs(pos - spittoon) > self.tolerance_mm:
            raise SpitInterlockError(
                f"printhead at {pos:.2f} mm, spittoon at {spittoon:.2f} +/- {self.tolerance_mm} mm "
                "— move it over the spittoon first")
        return pos

    def position_unknown(self) -> bool:
        try:
            self.printhead_position()
            return False
        except SpitInterlockError as exc:
            return "unknown" in str(exc)

    def _tolerance(self, anywhere: bool) -> float:
        """Maintenance jet/clean (lab 2026-12-15): ``anywhere`` drops the over-the-spittoon
        check. The head must still be known and stopped, and its position is still logged."""
        return math.inf if anywhere else self.tolerance_mm

    @staticmethod
    def target_label(pcc: int, hdc: int) -> str:
        return "all heads" if pcc == 0 and hdc == 0 else f"HDC {pcc}:{hdc}" if hdc else f"PCC {pcc}"

    def set_frequency(self, hz: int) -> None:
        """Set the spit/tickle frequency AND make it the one restored after spits/cleans."""
        self.client.set_spit_frequency(hz)
        self.base_freq_hz = hz

    def _fire(self, count: int, pcc: int, hdc: int, freq_hz: int | None,
              waveform: int = 0) -> None:
        """One SIG_SPIT, optionally at a temporary frequency (restored once the spit has run:
        SetSignal returns when PrintEngine accepts it, the fires take count/freq seconds)."""
        temp = freq_hz is not None and freq_hz != self.base_freq_hz
        if temp:
            self.client.set_spit_frequency(int(freq_hz))  # type: ignore[arg-type]
        try:
            self.client.spit(count, pcc, hdc, waveform)
        finally:
            if temp and self.base_freq_hz:
                time.sleep(count / float(freq_hz) + 0.05)  # type: ignore[arg-type]
                self.client.set_spit_frequency(self.base_freq_hz)
            elif temp:
                # No known base to return to (an operator on another PC can't read Meteor's
                # cfg): the frequency stays, so it becomes the base, as if set explicitly.
                self.base_freq_hz = int(freq_hz)  # type: ignore[arg-type]

    def spit(self, count: int, reason: str, layer: int | None = None,
             plan: PrintSettings | None = None, *, pcc: int = 0, hdc: int = 0,
             freq_hz: int | None = None, attested: bool = False,
             anywhere: bool = False, in_print: bool = False, waveform: int = 0,
             by_unblocker: bool = False) -> SpitRecord:
        """Interlocked spit on all heads (pcc=hdc=0) or one PCC/HDC, optionally at a temporary
        frequency. Raises SpitInterlockError (nothing fired) if the head isn't parked over the
        spittoon, or MeteorError if MetPrint rejects it."""
        self.ensure_connected()
        if freq_hz is not None and not 82 <= freq_hz <= 100_000:
            raise ValueError("spit frequency must be 82..100000 Hz")
        if self.clean_running:
            raise RuntimeError("a clean is running — cancel it first")
        if self.unblocking and not by_unblocker:
            raise RuntimeError("the unblocker is running — stop it first")
        detail = [self.target_label(pcc, hdc)] + ([f"{freq_hz} Hz"] if freq_hz else [])
        if attested and self.position_unknown():
            detail.append("position confirmed by operator")
        if anywhere:
            detail.append("anywhere")
        reason = f"{reason} · {' · '.join(detail)}"
        sched = SpitScheduler(
            SpitPolicy(count=int(count), spittoon_mm=self.spittoon_mm(plan),
                       position_tolerance_mm=self._tolerance(anywhere)),
            spit_fn=lambda c, w: self._fire(c, pcc, hdc, freq_hz, waveform),
            # A print homes the printhead in its setup, but the controller marks it homed ~1 s
            # after the home settles; the first prime can come sooner, so prints skip that check.
            position_fn=self._position_fn(attested, homed=not (anywhere or in_print)),
        )
        sched.policy.validate()
        with self._lock:
            rec = sched.spit_now(reason, layer)
        self.spits.append(rec)
        log.info("spit x%d at %.1f mm (%s)", rec.count, rec.position_mm, reason)
        return rec

    def queue_spit(self, count: int) -> None:
        """Mid-print manual spit: fire at the next point the head is parked over the spittoon."""
        if not 1 <= count <= 65535:
            raise ValueError("spit count must be 1..65535")
        with self._lock:
            self.pending_spit = max(count, self.pending_spit or 0)

    def cancel_queued_spit(self) -> None:
        with self._lock:
            self.pending_spit = None

    def _take_pending(self) -> int | None:
        with self._lock:
            n, self.pending_spit = self.pending_spit, None
            return n

    # ------------------------------------------------------------------ idle auto-spit
    AUTO_SPIT_INTERVAL_S = (5.0, 3600.0)

    def configure_auto_spit(
        self, *, enabled: bool, interval_s: float, count: int
    ) -> dict[str, Any]:
        lo, hi = self.AUTO_SPIT_INTERVAL_S
        if not lo <= float(interval_s) <= hi:
            raise ValueError(f"auto-spit interval must be {lo:g}–{hi:g} s")
        if not 1 <= int(count) <= 65535:
            raise ValueError("auto-spit count must be 1..65535")
        self.auto_spit = {"enabled": bool(enabled), "interval_s": float(interval_s),
                          "count": int(count)}
        self._auto_last = None  # a fresh setting spits at the next chance
        if self._auto_path is not None:
            self._auto_path.write_text(json.dumps(self.auto_spit))
        return self.auto_spit_state()

    def load_auto_spit(self, path: Path) -> None:
        """Use ``path`` to save the setting, and restore it from there if present."""
        self._auto_path = path
        try:
            saved = json.loads(path.read_text())
            self.configure_auto_spit(enabled=bool(saved["enabled"]),
                                     interval_s=float(saved["interval_s"]),
                                     count=int(saved["count"]))
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("ignoring unreadable auto-spit setting %s: %s", path, exc)

    def start_auto_spit(self, period_s: float = 0.5) -> None:
        """Run auto_spit_tick twice a second on a daemon thread until stop_auto_spit()."""
        self._auto_stop.clear()

        def loop() -> None:
            while not self._auto_stop.wait(period_s):
                try:
                    self.auto_spit_tick(time.monotonic())
                except Exception as exc:  # noqa: BLE001 - a bad tick must never kill the ticker
                    log.warning("auto-spit tick failed: %s", exc)

        threading.Thread(target=loop, name="meteor-auto-spit", daemon=True).start()

    def stop_auto_spit(self) -> None:
        self._auto_stop.set()

    def auto_spit_state(self) -> dict[str, Any]:
        waiting = self._auto_waiting if self.auto_spit["enabled"] else "off"
        return {**self.auto_spit, "waiting": waiting, "last_spit_at": self._auto_last}

    def _interlayer_tick(self, now: float) -> SpitRecord | None:
        """During a print: spit the plan's spit_count every spit_interval_s while the head waits
        over the spittoon between passes (never while a page is armed, never away from it)."""
        if self.hold_spits_fn():
            self._auto_waiting = "nozzle maintenance in progress"
            return None
        plan = self._plan_fn()
        if plan is None or not interlayer_spits(plan):
            self._auto_waiting = "a print is running (it spits on its own schedule)"
            return None
        if self._inter_last is not None and now - self._inter_last < plan.spit_interval_s:
            return None
        try:
            pos = self.printhead_position(homed=False)  # the print homed it in its setup
        except SpitInterlockError:
            return None  # moving or unknown: jetting or travelling, not waiting
        if abs(pos - self.spittoon_mm(plan)) > self.tolerance_mm:
            return None
        with self._arm_lock:
            if self.page_armed:
                return None
            try:
                rec = self.spit(int(plan.interlayer_spit_count), "interlayer", None, plan,
                                in_print=True)
            except (SpitInterlockError, MeteorError, RuntimeError, OSError) as exc:
                log.warning("interlayer spit skipped: %s", exc)
                return None
        self._inter_last = now
        return rec

    def auto_spit_tick(self, now: float) -> SpitRecord | None:
        """Called about once a second. Spits ``count`` when auto-spit is on, no print or clean is
        running, the interval has passed and the printhead is parked (stationary) over the
        spittoon. Never moves the head; anywhere else it just waits (``waiting`` says why)."""
        if self.print_active_fn():  # the print's interlayer spits, whatever the idle setting
            return self._interlayer_tick(now)
        a = self.auto_spit
        if not a["enabled"]:
            self._auto_waiting = "off"
            return None
        if self.clean_running or self.unblocking:
            self._auto_waiting = ("a clean is running" if self.clean_running
                                  else "the unblocker is running")
            return None
        if self._auto_last is not None and now - self._auto_last < a["interval_s"]:
            self._auto_waiting = f"next spit in {a['interval_s'] - (now - self._auto_last):.0f} s"
            return None
        try:
            pos = self.printhead_position()
        except SpitInterlockError as exc:
            self._auto_waiting = f"waiting for the printhead to stop over the spittoon ({exc})"
            return None
        if abs(pos - self.spittoon_mm()) > self.tolerance_mm:
            self._auto_waiting = (f"waiting for the printhead over the spittoon "
                                  f"({self.spittoon_mm():.1f} mm; it is at {pos:.1f} mm)")
            return None
        try:
            rec = self.spit(int(a["count"]), "auto · idle")
        except (SpitInterlockError, MeteorError, RuntimeError, OSError) as exc:
            self._auto_waiting = f"last auto-spit failed: {exc}"
            return None
        self._auto_last = now
        self._auto_waiting = f"next spit in {a['interval_s']:.0f} s"
        return rec

    # ------------------------------------------------------------------ timed clean
    @property
    def clean_running(self) -> bool:
        return self._clean is not None and self._clean["state"] == "running"

    def clean_status(self) -> dict[str, Any] | None:
        return dict(self._clean) if self._clean else None

    def start_clean(self, duration_s: float, freq_hz: int, pcc: int = 0, hdc: int = 0,
                    plan: PrintSettings | None = None, attested: bool = False,
                    anywhere: bool = False) -> dict[str, Any]:
        """Spit continuously for duration_s at freq_hz (duration x freq fires per nozzle), in
        ~1 s chunks: each chunk re-checks the spittoon interlock and the cancel flag, so a
        cancel or a moved carriage stops it within about a second. The base frequency is
        restored afterwards. Raises SpitInterlockError if the head isn't over the spittoon."""
        if not 0.1 <= duration_s <= 120:
            raise ValueError("clean time must be 0.1–120 s")
        if not 82 <= freq_hz <= 100_000:
            raise ValueError("clean frequency must be 82..100000 Hz")
        if self.clean_running:
            raise RuntimeError("a clean is already running")
        if self.unblocking:
            raise RuntimeError("the unblocker is running — stop it first")
        self.ensure_connected()
        spittoon = self.spittoon_mm(plan)
        posfn = self._position_fn(attested, homed=not anywhere)
        by_eye = attested and self.position_unknown()
        pos = posfn()
        tol = self._tolerance(anywhere)
        if anywhere:
            spittoon = pos  # logged where it actually cleaned
        if abs(pos - spittoon) > tol:
            raise SpitInterlockError(
                f"printhead at {pos:.2f} mm, spittoon at {spittoon:.2f} +/- {self.tolerance_mm} mm"
                " — refusing to clean onto the bed"
            )
        total = max(1, round(duration_s * freq_hz))
        self._clean_cancel.clear()
        self._clean = {
            "state": "running", "duration_s": duration_s, "freq_hz": freq_hz,
            "target": self.target_label(pcc, hdc)
            + (" · position confirmed by operator" if by_eye else "")
            + (" · anywhere" if anywhere else ""),
            "pcc": pcc, "hdc": hdc,
            "total": total, "fired": 0, "started": time.time(), "error": None,
        }
        threading.Thread(target=self._clean_loop, args=(spittoon, posfn, tol), name="meteor-clean",
                         daemon=True).start()
        return dict(self._clean)

    def cancel_clean(self) -> None:
        self._clean_cancel.set()

    def _clean_loop(self, spittoon: float, posfn: Callable[[], float],
                    tol: float | None = None) -> None:
        job = self._clean
        assert job is not None
        freq, chunk_max = int(job["freq_hz"]), max(1, min(65535, int(job["freq_hz"])))
        final, error = "done", None  # published LAST, after the log record (readers poll state)
        try:
            with self._lock:
                self.client.set_spit_frequency(freq)
                while job["fired"] < job["total"]:
                    if self._clean_cancel.is_set():
                        final = "cancelled"
                        break
                    pos = posfn()
                    if abs(pos - spittoon) > (self.tolerance_mm if tol is None else tol):
                        raise SpitInterlockError(f"printhead left the spittoon ({pos:.1f} mm)")
                    n = min(chunk_max, job["total"] - job["fired"])
                    self.client.spit(n, job["pcc"], job["hdc"])
                    job["fired"] += n
                    self._clean_cancel.wait(n / float(freq))  # let the chunk run
        except Exception as exc:  # noqa: BLE001 - report in status, never crash the thread
            final, error = "failed", str(exc)
            log.warning("clean failed: %s", exc)
        finally:
            try:
                if self.base_freq_hz and self.base_freq_hz != freq:
                    self.client.set_spit_frequency(self.base_freq_hz)
                elif not self.base_freq_hz:
                    self.base_freq_hz = freq  # no known base (remote operator): it stays
            except Exception as exc:  # noqa: BLE001
                log.warning("could not restore spit frequency: %s", exc)
            if job["fired"]:
                self.spits.append(SpitRecord(
                    time.time(), None,
                    f"clean {job['duration_s']:g}s @ {freq} Hz · {job['target']} · {final}",
                    int(job["fired"]), spittoon,
                ))
            job["ended"], job["error"] = time.time(), error
            job["state"] = final

    # ------------------------------------------------------------------ print steps
    def run_step(self, step: Step) -> dict[str, Any]:
        """Execute one compiled Meteor step (PrintController worker thread). Raises to FAULT."""
        plan = self._plan_fn()
        layer = step.print_layer if step.print_layer is not None else step.layer
        if step.kind == "meteor_arm":
            self.page_armed, self._inter_last = False, None
            self.ensure_connected()
            job = self._job_fn()
            if job is None:
                raise MeteorError("meteor_arm", "no sliced job selected")
            m = max(1, int(job.pages_per_layer))
            if plan.n_jet_passes != m:
                raise MeteorError(
                    "meteor_arm",
                    f"job {job.name} has {m} page{'s' if m > 1 else ''} per layer (one per jet "
                    f"pass) but the plan makes {plan.n_jet_passes} jet pass"
                    f"{'es' if plan.n_jet_passes > 1 else ''} — set jet passes to {m}",
                )
            if job.layer_count < plan.printing.n_layers:
                raise MeteorError(
                    "meteor_arm",
                    f"job {job.name} has {job.layer_count} pages but the plan prints "
                    f"{plan.printing.n_layers} layers",
                )
            return {"jobid": self.adapter.arm(job, bidirectional=plan.return_pass_jetting)}
        if step.kind == "meteor_spit":
            extra = self._take_pending()
            count = max(int(step.value or 0), extra or 0)
            reason = "scheduled" + (" + manual request" if extra else "")
            rec = self.spit(count, reason, layer, plan, in_print=True)
            return {"spit_count": rec.count, "position_mm": rec.position_mm, "reason": rec.reason}
        if step.kind == "meteor_trigger":
            # an in-flight interlayer spit finishes first; none until the page is confirmed
            with self._arm_lock:
                self.page_armed = True
            out: dict[str, Any] = {}
            pending = self._take_pending()
            if pending:
                try:
                    rec = self.spit(pending, "manual request (queued)", layer, plan,
                                    in_print=True)
                    out["spit_count"] = rec.count
                except SpitInterlockError as exc:
                    self.queue_spit(pending)  # not over the spittoon here: keep it for later
                    out["spit_deferred"] = str(exc)
            self.adapter.trigger = plan.meteor_trigger
            # A return-pass page is triggered by a software PD at the FAR end, whatever the
            # outbound trigger is (the hardware sensor sits at the start side).
            far = step.label == RETURN_TRIGGER_LABEL
            if (far or plan.meteor_trigger == "force_pd") and step.value is not None:
                # The image is counted from where the PD fires: refuse unless the printhead is
                # stopped at the park position, and log the encoder there for the run record.
                out.update(self._check_park(float(step.value)))
            self.adapter.fire_layer(layer, force_pd=True if far else None)
            return out
        if step.kind == "meteor_confirm":
            try:
                rec_c = self.adapter.confirm_layer(layer, timeout=float(step.value or 30.0),
                                                   pass_no=int(step.pass_no or 0))
            finally:
                self.page_armed = False
            self._record_swaths(layer)
            return {"doc_state": rec_c.state, "waited_s": round(rec_c.waited_s, 3),
                    **self.head_state()}
        if step.kind == "meteor_end":
            self.page_armed = False
            self.adapter.end_job()
            return {}
        raise MeteorError(step.kind, "unknown Meteor step kind")

    def head_state(self) -> dict[str, Any]:
        """The head's live drive voltage ("plane:head" -> V) and latest temperature, for the run
        log. Best effort: a failed read is recorded, never raised (it must not fault a print)."""
        out: dict[str, Any] = {}
        try:
            hv = self.client.get_calibration().get("HeadVoltages") or {}
            out["head_v"] = {f"{p}:{h}": float(str(raw).split(",")[0])
                             for p, hs in hv.items() if isinstance(hs, dict)
                             for h, raw in hs.items()}
        except (MeteorError, OSError, TimeoutError, ValueError) as exc:
            out["head_state_error"] = f"voltage read failed: {exc}"
        temps = self.head_temps_fn()
        if temps:
            out["head_c"] = dict(temps)
        return out

    def _park_problem(self, park_mm: float) -> tuple[str | None, float | None]:
        """(why the printhead doesn't count as parked, its position) — None when it does."""
        tel = (self._snapshot_fn() or {}).get("telemetry") or {}
        pos = (tel.get("positions") or {}).get(str(PRINTHEAD))
        if (tel.get("referenced") or {}).get(str(PRINTHEAD)) is not True or not isinstance(
                pos, int | float):
            return ("printhead position unknown or not referenced — a software PD needs a known "
                    "park position"), None
        if (tel.get("motion_complete") or {}).get(str(PRINTHEAD)) is False:
            return "printhead still moving at the PD park", float(pos)
        if abs(float(pos) - park_mm) > PARK_TOL_MM:
            return (f"printhead at {float(pos):.2f} mm, not at the PD park {park_mm:.2f} mm "
                    f"(± {PARK_TOL_MM} mm) — not firing"), float(pos)
        return None, float(pos)

    def _check_park(self, park_mm: float) -> dict[str, Any]:
        """The printhead must be referenced, stopped and within PARK_TOL_MM of the park before a
        software product detect. Telemetry can trail the move by a poll, so this re-reads for up
        to ``park_settle_s`` before refusing. Returns what it found (gantry mm, encoder px)."""
        deadline = time.monotonic() + self.park_settle_s
        while True:
            why, pos = self._park_problem(park_mm)
            if why is None or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if why is not None or pos is None:
            raise MeteorError("meteor_trigger", why or "printhead position unknown")
        out: dict[str, Any] = {"park_mm": pos}
        try:
            enc = self.client.encoder()
            out["park_encoder_px"] = _num(_field(enc, "scanningabsxcount"))
        except Exception:  # noqa: BLE001 - the audit reading must never stop the print
            pass
        return out

    def _swath_details(self, jobid: str) -> dict[str, Any]:
        """MetIndustrialSwathDetailsReq, asked at most once per job that Meteor refuses."""
        if jobid in self._swath_refused:
            return self._swath_refused[jobid]
        sd = self.client.swath_details(jobid)
        result = sd.get("result")
        if result not in (None, "Success"):
            self._swath_refused[jobid] = sd
        return sd

    def _record_swaths(self, layer: int) -> None:
        jobid = self.adapter.jobid
        if self.swath_sink is None or not jobid:
            return
        try:
            self.swath_sink(layer, self._swath_details(jobid))
        except Exception as exc:  # noqa: BLE001 - bookkeeping must never fault a print
            log.warning("could not record swaths for layer %s: %s", layer, exc)

    def abort(self) -> None:
        """Best effort on abort / fault: stop the Meteor queue and drop the job set."""
        self.cancel_queued_spit()
        try:
            self.adapter.end_job()
        except Exception as exc:  # noqa: BLE001 - cleanup must not raise
            log.warning("Meteor cleanup after abort failed: %s", exc)

    # ------------------------------------------------------------------ app lifecycle
    @property
    def is_local(self) -> bool:
        return self.client.host.lower() in LOCAL_HOSTS

    @staticmethod
    def running_app() -> dict[str, Any] | None:
        """The MetIndustrial / MetPrint process on THIS machine, if any."""
        import psutil

        for proc in psutil.process_iter(["name", "exe", "pid", "create_time"]):
            name = proc.info.get("name") or ""
            if name.lower() in (a.lower() for a in METEOR_APPS):
                return {"name": name, "exe": proc.info.get("exe"), "pid": proc.info.get("pid"),
                        "started": proc.info.get("create_time")}
        return None

    def launch_app(self, name: str = "MetIndustrial.exe") -> dict[str, Any]:
        if not self.is_local:
            raise RuntimeError("can only launch Meteor on the PC this operator runs on")
        if name not in METEOR_APPS:
            raise RuntimeError(f"unknown Meteor app {name!r}")
        if self.running_app() is not None:
            raise RuntimeError("a Meteor application is already running")
        exe = DEFAULT_APP_DIR / name
        if not exe.is_file():
            raise RuntimeError(f"{exe} not found")
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=flags, close_fds=True)
        return {"launched": name}

    def restart_app(self, timeout_s: float = 45.0) -> dict[str, Any]:
        """Shut MetIndustrial/MetPrint down through the Remote API (Meteor refuses while a job is
        active) and relaunch the same executable, so a cfg edit (e.g. a waveform) takes effect."""
        if not self.is_local:
            raise RuntimeError("can only restart Meteor on the PC this operator runs on")
        app = self.running_app()
        if app is None:
            raise RuntimeError("no Meteor application is running")
        self.ensure_connected()
        self.client.shutdown_app()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and self.running_app() is not None:
            time.sleep(0.5)
        if self.running_app() is not None:
            raise RuntimeError(f"{app['name']} did not exit within {timeout_s:.0f}s "
                               "(is a dialog open on the controller PC?)")
        self.client.close()
        self._connected = False
        exe = Path(app["exe"]) if app.get("exe") else DEFAULT_APP_DIR / app["name"]
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=flags, close_fds=True)
        return {"restarted": app["name"],
                "detail": "relaunched; it may take ~20 s to reconnect to the PCC"}

    def restart_and_wait(self, timeout_s: float = 90.0) -> None:
        """restart_app, then wait until the Remote API answers again (the PCC needs ~20 s)."""
        self.restart_app()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            time.sleep(2.0)
            try:
                self.ensure_connected()
                self.client.query_api()
                time.sleep(3.0)  # let it finish talking to the PCC
                return
            except Exception:  # noqa: BLE001 - still starting
                continue
        raise RuntimeError(f"Meteor did not come back within {timeout_s:.0f} s after the restart")

    # ------------------------------------------------------------------ live swaths
    def live_swaths(self) -> dict[str, Any]:
        """The current job's swaths (MetIndustrial), the encoder, and recent job events. Read on
        demand while the Live swaths tab is open; nothing here changes the machine."""
        self.ensure_connected()
        cur = self.client.current_job_state()
        jobid = str(_field(cur, "jobid") or "") or (self.adapter.jobid or "")
        out: dict[str, Any] = {
            "jobid": jobid or None,
            "job_state": _field(cur, "jobstate"),
            "file": _field(cur, "filename") or None,
            "printed": _field(cur, "printednum"),
            "swaths": [], "swaths_required": None, "swath_result": None,
        }
        if jobid:
            sd = self._swath_details(jobid)
            out["swath_result"] = sd.get("result")
            out["swaths"] = [normalize_swath(i, s) for i, s in enumerate(sd.get("swaths") or [])
                             if isinstance(s, dict)]
            req = _field(sd, "swathsrequired")
            try:
                out["swaths_required"] = int(req) if req not in (None, "") else None
            except (TypeError, ValueError):
                out["swaths_required"] = None
        enc = self.client.encoder()
        out["encoder"] = {
            "frequency_hz": _num(_field(enc, "frequency")),
            "pd_count": _num(_field(enc, "pdcount")),
            "scan_x_px": _num(_field(enc, "scanningabsxcount")),
        }
        recs = [r for key, dq in list(self.client.job_events.items()) if key != "*"
                for r in list(dq)]
        recs.sort(key=lambda r: r.t)
        out["events"] = [{"t": r.t, "jobid": r.jobid, "state": str(getattr(r.state, "value",
                                                                          r.state))}
                         for r in recs[-20:]][::-1]
        out["now"] = time.time()
        return out

    # ------------------------------------------------------------------ UI
    def telemetry(self) -> dict[str, Any]:
        try:
            self.ensure_connected()
            tel = self.adapter.telemetry()
            reachable = True
        except OSError as exc:
            tel, reachable = {"error": str(exc)}, False
        try:
            spittoon: float | None = self.spittoon_mm()
        except Exception:  # noqa: BLE001
            spittoon = None
        # Shown even unhomed (the Jet & clean window needs it); at_spittoon needs a homed head.
        head: float | None = None
        homed = False
        try:
            head = self.printhead_position(homed=False)
            self.printhead_position()
            homed = True
        except SpitInterlockError:
            pass
        try:
            app = self.running_app() if self.is_local else None
        except Exception:  # noqa: BLE001 - psutil access issues must not break telemetry
            app = None
        tel["errors"] = [
            {"t": r.last_t, "text": r.text, "benign": is_benign_error(r.text), "count": r.count}
            for r in sorted(list(self.client.error_log.values()), key=lambda r: r.last_t)[-30:]
        ]
        return {
            "enabled": True,
            "host": self.client.host,
            "local": self.is_local,
            "app": app,
            "reachable": reachable,
            **tel,
            "spittoon_mm": spittoon,
            "printhead_mm": head,
            "at_spittoon": homed and head is not None and spittoon is not None
            and abs(head - spittoon) <= self.tolerance_mm,
            "pending_spit": self.pending_spit,
            "clean": self.clean_status(),
            "base_freq_hz": self.base_freq_hz,
            "spits": [
                {"t": r.t, "layer": r.layer, "count": r.count, "reason": r.reason,
                 "position_mm": r.position_mm}
                for r in list(self.spits)[-10:]
            ],
            "confirms": [
                {"layer": c.layer, "state": c.state, "waited_s": round(c.waited_s, 3)}
                for c in self.adapter.confirms[-10:]
            ],
            "now": time.time(),
        }
