"""Unblocker: an in-place nozzle purge (Matt 2026-12-17, modeled on Xaar's own purge routine).

Bursts of SIG_SPIT on every nozzle, sized in seconds, at a chosen waveform slot, spit frequency and
head drive voltage, with rests between bursts so the ink flow can carry the heat away. Over the
spittoon only (every burst goes through the service's spit interlock).

What it changes, and how each is put back however the program ends (done, stopped, aborted,
failed):
- head voltage (Meteor's live HeadVoltages): the old values are saved to disk FIRST, restored in
  ``finally`` and read back; if that fails the file stays and the page offers "restore";
- spit frequency (shared with idle tickle): back to the service's base frequency;
- a temporary spit waveform (slot >= 1): a one-drop spit with slot 255 reloads the print waveform
  (Meteor also reloads it at the next job start).

It stops early on a head over ``temp_limit_c``, a head temperature it can't read (0.0 = no
reading, never "cool"), or any new non-benign Meteor error.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from vention_printer_interface.control.meteor_service import MeteorService
from vention_printer_interface.meteor_remote.client import is_benign_error
from vention_printer_interface.meteor_remote.spit import SpitInterlockError
from vention_printer_interface.meteor_remote.waveform import overclock_message

log = logging.getLogger(__name__)

MAX_FIRES = 65535  # Meteor's limit per SIG_SPIT
RELOAD_PRINT_WAVEFORM = 255
TEMP_POLL_S = 0.5


class UnblockerError(ValueError):
    """The program can't run as asked (nothing was changed)."""


@dataclass(frozen=True)
class UnblockerProgram:
    slot: int  # 0 = the print waveform; 1..100 = a temporary spit waveform from that cfg slot
    freq_hz: int
    burst_s: float
    rest_s: float
    bursts: int
    voltage: float | None  # head drive voltage for the program; None = leave it
    max_hz: float | None  # the waveform's highest frequency (inspector); None = unknown
    max_voltage: bool = False  # take each head to its own drive limit for the program

    @property
    def fires(self) -> int:
        return round(self.burst_s * self.freq_hz)


class Unblocker:
    def __init__(self, svc: MeteorService, *, restore_path: Path,
                 cap_fn: Callable[[int, int, list[float]], float | None],
                 temp_limit_c: float = 45.0,
                 wait_fn: Callable[[float], bool] | None = None) -> None:
        self.svc = svc
        self.restore_path = restore_path
        self.cap_fn = cap_fn  # (pcc, hdc, live row offsets) -> highest safe drive voltage
        self.temp_limit_c = temp_limit_c
        self._stop = threading.Event()
        self.wait_fn = wait_fn or self._stop.wait  # True = stop requested
        self.on_burst: Callable[[int], None] = lambda i: None  # test hook, after each burst
        self._state: dict[str, Any] = {"state": "idle"}
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ public
    @property
    def running(self) -> bool:
        return self._state.get("state") == "running"

    def status(self) -> dict[str, Any]:
        return {**self._state, "pending_restore": self.restore_path.exists(),
                "temp_limit_c": self.temp_limit_c}

    def check(self, p: UnblockerProgram) -> None:
        """Refuse a program that can't run safely, before anything is touched."""
        if p.max_hz is None:
            raise UnblockerError(
                "this waveform's highest frequency is unknown — enter its clock period (SCLK) "
                "in the waveform inspector first, so the head is never asked to fire faster "
                "than the waveform allows")
        msg = overclock_message(p.freq_hz, p.max_hz)
        if msg:
            raise UnblockerError(msg)
        if not 1 <= p.fires <= MAX_FIRES:
            raise UnblockerError(
                f"{p.fires:,} fires per burst ({p.burst_s:g} s at {p.freq_hz:,} Hz): Meteor "
                f"takes 1..{MAX_FIRES} per spit — shorten the burst")
        if not 1 <= p.bursts <= 50 or not 0 <= p.rest_s <= 120 or not 0 <= p.slot <= 100:
            raise UnblockerError("bursts 1..50, rest 0..120 s, waveform slot 0..100")
        if p.voltage is not None and p.max_voltage:
            raise UnblockerError("give a voltage or ask for the maximum, not both")
        if p.voltage is not None and not 10.0 <= p.voltage <= 40.0:
            raise UnblockerError("voltage must be a real drive voltage (10..40 V)")

    def start(self, p: UnblockerProgram,
              before: Callable[[], None] | None = None) -> dict[str, Any]:
        self.check(p)
        if self.running:
            raise RuntimeError("the unblocker is already running")
        self._thread = threading.Thread(target=self.run, args=(p, before), name="unblocker",
                                        daemon=True)
        self._thread.start()
        return self.status()

    def stop(self) -> None:
        self._stop.set()

    def restore_saved(self) -> dict[str, Any]:
        """Put back voltages a run saved but couldn't restore (crash, Setup window open...)."""
        saved = json.loads(self.restore_path.read_text())["HeadVoltages"]
        self._apply_voltages(saved)
        self.restore_path.unlink()
        return self.status()

    # ------------------------------------------------------------------ the program
    def run(self, p: UnblockerProgram,
            before: Callable[[], None] | None = None) -> dict[str, Any]:
        """``before`` runs first, inside the program (e.g. restart MetPrint so it loads the
        waveform's new cfg slot); if it fails, nothing is changed or fired."""
        self.check(p)
        if self.running:
            raise RuntimeError("the unblocker is already running")
        svc = self.svc
        if svc.clean_running:
            raise RuntimeError("a clean is running — cancel it first")
        if svc.print_active_fn():
            raise RuntimeError("not during a print")
        self._stop.clear()
        self._state = {"state": "running", "program": asdict(p), "fires": p.fires,
                       "bursts_done": 0, "reason": None, "started": time.time(),
                       "restored": None, "restore_error": None}
        svc.unblocking = True
        saved: dict[str, Any] | None = None
        freq_set = spat_on_slot = False
        try:
            if before is not None:
                self._state["phase"] = "restarting MetPrint so it loads the waveform"
                before()
                self._state["phase"] = None
            svc.ensure_connected()
            seen_t = max((t for t, _ in svc.client.errors), default=0.0)
            svc.check_over_spittoon()  # before anything is changed
            heads = self._heads()
            if p.voltage is not None or p.max_voltage:
                saved = self._raise_voltage(p.voltage, to_max=p.max_voltage)
            self._check_head(heads, seen_t)
            svc.client.set_spit_frequency(p.freq_hz)
            freq_set = True
            for i in range(p.bursts):
                svc.spit(p.fires, f"unblocker burst {i + 1}/{p.bursts}", waveform=p.slot,
                         by_unblocker=True)
                spat_on_slot = spat_on_slot or p.slot > 0
                self._state["bursts_done"] = i + 1
                self.on_burst(i)
                if self._rest(p.burst_s + (p.rest_s if i + 1 < p.bursts else 0.0),
                              heads, seen_t):
                    self._state["state"] = "stopped"
                    break
            else:
                self._state["state"] = "done"
        except _AbortError as exc:
            self._state.update(state="aborted", reason=str(exc))
        except (SpitInterlockError, RuntimeError, UnblockerError) as exc:
            self._state.update(state="failed", reason=str(exc))
            if isinstance(exc, UnblockerError) and saved is None and not freq_set:
                svc.unblocking = False
                self._state["state"] = "idle"
                raise
        except Exception as exc:  # noqa: BLE001 - always fall through to the restore
            log.warning("unblocker failed: %s", exc)
            self._state.update(state="failed", reason=str(exc))
        finally:
            self._put_back(saved, freq_set, spat_on_slot)
            svc.unblocking = False
            self._state["ended"] = time.time()
        log.info("unblocker %s: %s", self._state["state"], self._state.get("reason"))
        return self.status()

    # ------------------------------------------------------------------ pieces
    def _heads(self) -> list[tuple[int, int]]:
        hv = self.svc.client.get_calibration().get("HeadVoltages") or {}
        out = [(int(p), int(h)) for p, hs in hv.items() if isinstance(hs, dict) for h in hs]
        return out or [(1, 1)]

    def _raise_voltage(self, volts: float | None, to_max: bool = False) -> dict[str, Any]:
        hv = self.svc.client.get_calibration().get("HeadVoltages") or {}
        if not hv:
            raise RuntimeError("Meteor reported no head voltages to change")
        new: dict[str, dict[str, str]] = {}
        for p, hs in hv.items():
            for h, raw in hs.items():
                vals = str(raw).split(",")
                offsets = [float(x) for x in vals[1:5] if x.strip()]
                cap = self.cap_fn(int(p), int(h), offsets)
                if cap is None:
                    raise UnblockerError("this head's drive limit is unknown (Meteor's config "
                                         "isn't readable here) — run without a voltage change")
                target = cap if to_max or volts is None else volts
                # Meteor stores 0.1 V steps and rounds half up (bench: 26.65 -> 26.7, over the
                # cap), so step DOWN first: the head never sits above its limit.
                target = math.floor(target * 10 + 1e-6) / 10
                if target > cap + 1e-9:
                    raise UnblockerError(
                        f"{target:g} V is above head {p}:{h}'s drive limit of {cap:g} V (no ASIC "
                        "may see more than 29 V once its row offset and trim are added)")
                new.setdefault(p, {})[h] = ",".join([f"{target:g}", *vals[1:]])
        saved: dict[str, Any] = json.loads(json.dumps(hv))
        tmp = self.restore_path.with_name(self.restore_path.name + ".tmp")
        tmp.write_text(json.dumps({"HeadVoltages": saved, "at": time.time()}))
        tmp.replace(self.restore_path)  # on disk BEFORE the head is touched
        self._apply_voltages(new)
        return saved

    def _apply_voltages(self, hv: dict[str, Any]) -> None:
        r = self.svc.client.update_calibration(HeadVoltages=hv)
        if r.get("result") not in (None, "Success"):
            raise RuntimeError(f"Meteor refused the voltage change ({r.get('result')}) — "
                               "is its Setup window open?")
        back = self.svc.client.get_calibration().get("HeadVoltages") or {}
        for p, hs in hv.items():
            for h, raw in hs.items():
                want = str(raw).split(",")[0]
                got = str((back.get(p) or {}).get(h, "")).split(",")[0]
                if not got or abs(float(got) - float(want)) > 0.01:
                    raise RuntimeError(f"head {p}:{h} reads {got or 'nothing'} V after "
                                       f"setting {want} V")

    def _check_head(self, heads: list[tuple[int, int]], seen_t: float) -> None:
        for pcc, hdc in heads:
            try:
                t = float(self.svc.client.head_temperature(pcc, hdc, 1))
            except Exception as exc:  # noqa: BLE001
                raise _AbortError(f"head {pcc}:{hdc} temperature unreadable ({exc})") from exc
            if t <= 0.0:
                raise _AbortError(f"head {pcc}:{hdc} temperature unreadable (reads {t:g} °C "
                                  "— is the head powered?)")
            if t > self.temp_limit_c:
                raise _AbortError(f"head {pcc}:{hdc} at {t:.1f} °C, over the "
                                  f"{self.temp_limit_c:g} °C limit — let it cool with the ink "
                                  "flowing")
        for t_, text in list(self.svc.client.errors):
            if t_ > seen_t and not is_benign_error(text):
                raise _AbortError(f"Meteor reported an error: {text}")

    def _rest(self, seconds: float, heads: list[tuple[int, int]], seen_t: float) -> bool:
        """Wait out a burst and its rest, watching the head. True = stop requested."""
        left = seconds
        while left > 1e-9:
            self._check_head(heads, seen_t)
            step = min(TEMP_POLL_S, left)
            if self._stop.is_set() or self.wait_fn(step):
                return True
            left -= step
        self._check_head(heads, seen_t)
        return self._stop.is_set()

    def _put_back(self, saved: dict[str, Any] | None, freq_set: bool, slot_used: bool) -> None:
        svc = self.svc
        if freq_set and svc.base_freq_hz:
            try:
                svc.client.set_spit_frequency(svc.base_freq_hz)
            except Exception as exc:  # noqa: BLE001
                log.warning("unblocker: spit frequency not restored: %s", exc)
                self._state["restore_error"] = f"spit frequency not restored: {exc}"
        if slot_used:
            try:
                svc.spit(1, "unblocker: reload the print waveform",
                         waveform=RELOAD_PRINT_WAVEFORM, by_unblocker=True)
            except Exception as exc:  # noqa: BLE001
                self._state["restore_error"] = (
                    f"print waveform not reloaded ({exc}) — Meteor reloads it at the next job "
                    "start")
        if saved is not None:
            try:
                self._apply_voltages(saved)
                self.restore_path.unlink(missing_ok=True)
                self._state["restored"] = True
            except Exception as exc:  # noqa: BLE001
                log.warning("unblocker: voltages not restored: %s", exc)
                self._state.update(restored=False,
                                   restore_error=f"head voltage not restored: {exc}")


class _AbortError(Exception):
    """A safety stop (hot head, no temperature, Meteor error)."""
