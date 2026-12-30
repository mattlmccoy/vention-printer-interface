"""Printhead health for the Meteor page: temperatures, identity, PrintEngine errors, pause rules
and the head-power watchdog.

One ``MeteorHealth`` per operator, beside ``MeteorService``. A single background thread:
- finds the heads once (probes PCC 1..2, HDC 1..8, head 1; Meteor answers HeadIdNotExist for an
  empty slot, and these reads make no PrintEngine errors - verified live 2026-12-09);
- reads each head's temperature every ``temp_period_s`` into a rolling history (60 min);
- reads each head's serial once (Xaar 200X heads don't report one: ``headsupported`` false);
- turns every new, non-benign PrintEngine error into a log entry that says what VPI did; a repeat
  adds to that entry's count and last-seen time, and still applies the rules below;
- applies the rules: pause the VPI print (not just Meteor's queue, so motion stops too) on an
  error and/or when a head gets hotter than a limit, but only while a print is RUNNING;
- keeps the head-power watchdog alive when enabled: Meteor powers the heads off unless the
  operator renews it within ``timeout_s``. A graceful stop disarms it (sends 0) so an operator
  restart doesn't cut head power; a crash, sleep or lost network lets it expire.

Rules and watchdog settings persist in ``<experiments root>/.meteor_health.json``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from vention_printer_interface.meteor_remote.client import (
    ErrorRecord,
    error_message,
    is_benign_error,
)

log = logging.getLogger(__name__)

HEAD_SLOTS = tuple((pcc, hdc, 1) for pcc in (1, 2) for hdc in range(1, 9))
TEMP_PERIOD_S = 5.0
HISTORY_S = 3600.0
RETRY_S = 10.0
WATCHDOG_MAX_S = 65


class HealthClient(Protocol):
    host: str
    error_log: dict[str, ErrorRecord]

    def head_temperature(self, pcc: int = 1, hdc: int = 1, head: int = 1) -> float: ...
    def hdc_serial(self, pcc: int = 1, hdc: int = 1) -> dict[str, Any]: ...
    def power_watchdog(self, seconds: int) -> dict[str, Any]: ...


def head_key(pcc: int, hdc: int, head: int) -> str:
    return f"{pcc}:{hdc}:{head}"


@dataclass
class HealthSettings:
    pause_on_error: bool = False
    temp_limit_c: float | None = None
    watchdog_enabled: bool = False
    watchdog_timeout_s: int = 20

    @classmethod
    def load(cls, path: Path | None) -> HealthSettings:
        if path is None or not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text())
            known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
            s = cls(**known)
            s.validate()
            return s
        except (OSError, ValueError, TypeError) as exc:
            log.warning("ignoring unreadable %s: %s", path, exc)
            return cls()

    def validate(self) -> None:
        if not 1 <= int(self.watchdog_timeout_s) <= WATCHDOG_MAX_S:
            raise ValueError(f"watchdog timeout must be 1..{WATCHDOG_MAX_S} s")
        if self.temp_limit_c is not None and not 10.0 <= float(self.temp_limit_c) <= 90.0:
            raise ValueError("temperature limit must be 10..90 °C")

    def save(self, path: Path | None) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2))
        tmp.replace(path)


@dataclass
class WatchdogState:
    armed: bool = False
    last_renewal: float | None = None
    last_error: str | None = None
    renewals: int = 0


@dataclass
class HealthEvent:
    t: float
    kind: str  # "error" | "temperature"
    text: str
    action: str  # what VPI did
    paused: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    count: int = 1
    first_t: float | None = None  # ``t`` is the latest occurrence


class MeteorHealth:
    def __init__(
        self,
        client: HealthClient,
        *,
        connect_fn: Callable[[], None],
        print_running_fn: Callable[[], bool],
        pause_fn: Callable[[str], None],
        event_fn: Callable[[str, dict[str, Any] | None], None] | None = None,
        settings_path: Path | None = None,
        temp_period_s: float = TEMP_PERIOD_S,
        history_s: float = HISTORY_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self._connect_fn, self._running_fn, self._pause_fn = connect_fn, print_running_fn, pause_fn
        self._event_fn = event_fn or (lambda kind, data: None)
        self.settings_path = settings_path
        self.settings = HealthSettings.load(settings_path)
        self.temp_period_s = temp_period_s
        self._clock = clock
        self.heads: list[tuple[int, int, int]] | None = None  # None until discovered
        self.serials: dict[str, dict[str, Any]] = {}
        self.latest: dict[str, float] = {}
        self.history: deque[tuple[float, dict[str, float]]] = deque(
            maxlen=max(1, int(history_s / max(temp_period_s, 0.1)) + 1))
        self.events: deque[HealthEvent] = deque(maxlen=100)
        self.watchdog = WatchdogState()
        self.reachable: bool | None = None
        self.last_error: str | None = None
        self._started_t = clock()  # only errors after the operator started count
        self._errors_counted: dict[str, int] = {}  # message -> occurrences already handled
        self._next_temp = 0.0
        self._next_watchdog = 0.0
        self._next_retry = 0.0
        self._over_limit: set[str] = set()  # heads that already tripped (re-arm below the limit)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="meteor-health", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Graceful stop: disarm the watchdog so restarting the operator doesn't power the
        heads off. (A crash never gets here, so the watchdog expires as intended.)"""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        if self.watchdog.armed:
            try:
                self.client.power_watchdog(0)
            except Exception as exc:  # noqa: BLE001 - best effort on shutdown
                log.warning("could not disarm the head-power watchdog: %s", exc)
            self.watchdog.armed = False

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - never let the monitor die
                log.exception("meteor health tick failed")
            self._stop.wait(0.5)

    # ------------------------------------------------------------------ one tick
    def tick(self) -> None:
        now = self._clock()
        if now < self._next_retry:
            return
        try:
            self._connect_fn()
        except OSError as exc:
            self._unreachable(now, exc)
            return
        with self._lock:
            try:
                if self.settings.watchdog_enabled and now >= self._next_watchdog:
                    self._renew_watchdog(now)
                if self.heads is None:
                    self._discover()
                if now >= self._next_temp:
                    self._next_temp = now + self.temp_period_s
                    self._read_temperatures(now)
                self._check_errors()
                self.reachable, self.last_error = True, None
            except (OSError, TimeoutError) as exc:
                self._unreachable(now, exc)

    def _unreachable(self, now: float, exc: BaseException) -> None:
        self.reachable, self.last_error = False, str(exc)
        self._next_retry = now + RETRY_S

    def _discover(self) -> None:
        found: list[tuple[int, int, int]] = []
        for pcc, hdc, head in HEAD_SLOTS:
            try:
                self.client.head_temperature(pcc, hdc, head)
            except (OSError, TimeoutError):
                raise
            except Exception:  # noqa: BLE001 - HeadIdNotExist and friends: an empty slot
                continue
            found.append((pcc, hdc, head))
        self.heads = found
        for pcc, hdc, head in found:
            try:
                r = self.client.hdc_serial(pcc, hdc)
                sn = str(r.get("serialnumber") or "").strip()
                self.serials[head_key(pcc, hdc, head)] = {
                    "serial": sn or None, "supported": bool(r.get("headsupported")),
                }
            except (OSError, TimeoutError):
                raise
            except Exception as exc:  # noqa: BLE001
                self.serials[head_key(pcc, hdc, head)] = {"serial": None, "supported": False,
                                                          "error": str(exc)}
        log.info("Meteor heads found: %s", [head_key(*h) for h in found] or "none")

    def rediscover(self) -> None:
        with self._lock:
            self.heads = None
            self._next_temp = 0.0

    def _read_temperatures(self, now: float) -> None:
        temps: dict[str, float] = {}
        for pcc, hdc, head in self.heads or []:
            try:
                temps[head_key(pcc, hdc, head)] = round(
                    float(self.client.head_temperature(pcc, hdc, head)), 1)
            except (OSError, TimeoutError):
                raise
            except Exception as exc:  # noqa: BLE001 - one head failing doesn't stop the rest
                log.debug("temperature read failed for %s: %s", head_key(pcc, hdc, head), exc)
        if not temps:
            return
        self.latest = temps
        self.history.append((now, temps))
        limit = self.settings.temp_limit_c
        for key, temp in temps.items():
            if limit is None or temp <= limit:
                self._over_limit.discard(key)
                continue
            if key in self._over_limit:
                continue  # already reported; re-arms once it cools below the limit
            self._over_limit.add(key)
            self._record(now, "temperature", f"head {key} at {temp:.1f} °C (limit {limit:g} °C)",
                         {"head": key, "temp_c": temp, "limit_c": limit})

    def _check_errors(self) -> None:
        for message, rec in list(self.client.error_log.items()):
            count = rec.count  # read once: the downlink thread keeps adding
            new = count - self._errors_counted.get(message, 0)
            if not new or rec.last_t <= self._started_t:
                continue
            self._errors_counted[message] = count
            if not is_benign_error(rec.text):
                self._record(rec.last_t, "error", rec.text, {}, count=new)

    def _record(self, t: float, kind: str, text: str, extra: dict[str, Any],
                count: int = 1) -> None:
        wants_pause = (self.settings.pause_on_error if kind == "error"
                       else self.settings.temp_limit_c is not None)
        running = self._running_fn()
        paused = False
        if wants_pause and running:
            reason = (f"Meteor error: {text}" if kind == "error"
                      else f"head too hot: {text}")
            try:
                self._pause_fn(reason)
                paused, action = True, "paused the print"
            except Exception as exc:  # noqa: BLE001
                action = f"pause failed: {exc}"
        elif wants_pause:
            action = "logged (no print running)"
        else:
            action = "logged only"
        ev = HealthEvent(t, kind, text, action, paused, extra, count, t)
        if kind == "error":
            old = next((e for e in self.events if e.kind == kind and e.action == action
                        and error_message(e.text) == error_message(text)), None)
            if old is not None:  # a repeat: one entry, moved to the latest
                self.events.remove(old)
                ev.count, ev.first_t = old.count + count, old.first_t
            extra = {**extra, "count": count}
        self.events.append(ev)
        self._event_fn(f"meteor_health_{kind}", {"text": text, "action": action, **extra})

    # ------------------------------------------------------------------ watchdog
    def _renew_watchdog(self, now: float, timeout_s: int | None = None) -> None:
        timeout = int(timeout_s or self.settings.watchdog_timeout_s)
        self._next_watchdog = now + max(1.0, timeout / 4.0)
        try:
            self.client.power_watchdog(timeout)
        except (OSError, TimeoutError):
            raise
        except Exception as exc:  # noqa: BLE001
            self.watchdog.last_error = str(exc)
            return
        self.watchdog.armed = True
        self.watchdog.last_renewal = now
        self.watchdog.last_error = None
        self.watchdog.renewals += 1

    def set_watchdog(self, enabled: bool, timeout_s: int) -> None:
        """Arm (renew now) or disarm (send 0) the head-power watchdog, and remember it."""
        new = HealthSettings(**{**asdict(self.settings), "watchdog_enabled": enabled,
                                "watchdog_timeout_s": int(timeout_s)})
        new.validate()
        with self._lock:
            self._connect_fn()
            if enabled:
                self.watchdog.armed = False
                self._renew_watchdog(self._clock(), new.watchdog_timeout_s)
                if not self.watchdog.armed:
                    raise RuntimeError(f"Meteor refused the watchdog: {self.watchdog.last_error}")
                self.settings = new
            else:
                self.client.power_watchdog(0)
                self.watchdog.armed = False
                self.settings = new
            self.settings.save(self.settings_path)
        self._event_fn("meteor_watchdog", {"enabled": enabled, "timeout_s": int(timeout_s)})

    def set_rules(self, pause_on_error: bool, temp_limit_c: float | None) -> None:
        new = HealthSettings(**{**asdict(self.settings), "pause_on_error": pause_on_error,
                                "temp_limit_c": temp_limit_c})
        new.validate()
        with self._lock:
            self.settings = new
            self._over_limit.clear()
            self.settings.save(self.settings_path)
        self._event_fn("meteor_health_rules",
                       {"pause_on_error": pause_on_error, "temp_limit_c": temp_limit_c})

    # ------------------------------------------------------------------ UI
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            heads = [
                {"key": head_key(*h), "pcc": h[0], "hdc": h[1], "head": h[2],
                 "temp_c": self.latest.get(head_key(*h)),
                 **self.serials.get(head_key(*h), {"serial": None, "supported": False})}
                for h in self.heads or []
            ]
            return {
                "reachable": self.reachable,
                "error": self.last_error,
                "discovered": self.heads is not None,
                "heads": heads,
                "temp_period_s": self.temp_period_s,
                "history": [{"t": t, "temps": temps} for t, temps in self.history],
                "events": [asdict(e) for e in reversed(self.events)],
                "rules": {"pause_on_error": self.settings.pause_on_error,
                          "temp_limit_c": self.settings.temp_limit_c},
                "watchdog": {
                    "enabled": self.settings.watchdog_enabled,
                    "timeout_s": self.settings.watchdog_timeout_s,
                    "renew_every_s": max(1.0, self.settings.watchdog_timeout_s / 4.0),
                    **asdict(self.watchdog),
                },
                "now": self._clock(),
            }
