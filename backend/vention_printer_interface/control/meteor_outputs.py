"""Meteor's spare general-purpose outputs (PCC GPIO 1..4): names, manual switches and rules.

Each output has a name (what is wired to it) and a rule:
- ``manual``: switched by hand from the console (the default; VPI never touches it otherwise);
- ``printing``: on while a VPI print is running, off otherwise;
- ``cleaning``: on while a timed clean runs (spittoon vacuum, say), off otherwise.

Meteor doesn't report output state, so ``state`` is what VPI last set (None = not set since the
operator started). A background loop brings rule outputs to their rule's state, sending only
changes; failures are recorded, never raised. On a graceful stop rule outputs are switched off
(their condition is no longer watched); manual outputs are left as they are.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)

RULES = ("manual", "printing", "cleaning")
N_OUTPUTS = 4


class OutputClient(Protocol):
    def set_output(self, output: int, state: bool, pcc: int = 1,
                   hdc: int = 0) -> dict[str, Any]: ...


@dataclass
class OutputConfig:
    name: str = ""
    rule: str = "manual"


@dataclass
class OutputsSettings:
    outputs: list[OutputConfig] = field(default_factory=lambda: [OutputConfig() for _ in range(4)])

    @classmethod
    def load(cls, path: Path | None) -> OutputsSettings:
        if path is None or not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text())
            outs = [OutputConfig(**{k: o[k] for k in ("name", "rule") if k in o})
                    for o in raw.get("outputs", [])][:N_OUTPUTS]
            outs += [OutputConfig() for _ in range(N_OUTPUTS - len(outs))]
            if any(o.rule not in RULES for o in outs):
                raise ValueError("unknown rule")
            return cls(outputs=outs)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            log.warning("ignoring unreadable %s: %s", path, exc)
            return cls()

    def save(self, path: Path | None) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2))
        tmp.replace(path)


class MeteorOutputs:
    def __init__(
        self,
        client: OutputClient,
        *,
        connect_fn: Callable[[], None],
        print_running_fn: Callable[[], bool],
        cleaning_fn: Callable[[], bool],
        event_fn: Callable[[str, dict[str, Any] | None], None] | None = None,
        settings_path: Path | None = None,
        pcc: int = 1,
        period_s: float = 0.5,
    ) -> None:
        self.client, self.pcc, self.period_s = client, pcc, period_s
        self._connect_fn, self._printing, self._cleaning = connect_fn, print_running_fn, cleaning_fn
        self._event_fn = event_fn or (lambda kind, data: None)
        self.settings_path = settings_path
        self.settings = OutputsSettings.load(settings_path)
        self.state: list[bool | None] = [None] * N_OUTPUTS
        self.changed_at: list[float | None] = [None] * N_OUTPUTS
        self.last_error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def _check(n: int) -> int:
        if not 1 <= n <= N_OUTPUTS:
            raise ValueError(f"output must be 1..{N_OUTPUTS}")
        return n - 1

    def _set(self, i: int, on: bool, why: str) -> None:
        self._connect_fn()
        self.client.set_output(i + 1, on, self.pcc, 0)
        self.state[i], self.changed_at[i] = on, time.time()
        self._event_fn("meteor_output", {"output": i + 1, "on": on, "why": why,
                                         "name": self.settings.outputs[i].name})

    # ------------------------------------------------------------------------------- config
    def configure(self, n: int, *, name: str, rule: str) -> None:
        i = self._check(n)
        if rule not in RULES:
            raise ValueError(f"rule must be one of {RULES}")
        with self._lock:
            self.settings.outputs[i] = OutputConfig(name=name.strip()[:40], rule=rule)
            self.settings.save(self.settings_path)

    def set_manual(self, n: int, on: bool) -> None:
        i = self._check(n)
        with self._lock:
            if self.settings.outputs[i].rule != "manual":
                raise RuntimeError(f"output {n} follows the '{self.settings.outputs[i].rule}' "
                                   "rule; set it to manual to switch it by hand")
            self._set(i, on, "manual")

    # --------------------------------------------------------------------------------- rules
    def tick(self) -> None:
        with self._lock:
            want = {"printing": self._printing(), "cleaning": self._cleaning()}
            for i, cfg in enumerate(self.settings.outputs):
                if cfg.rule == "manual":
                    continue
                desired = bool(want[cfg.rule])
                if self.state[i] == desired:
                    continue
                try:
                    self._set(i, desired, cfg.rule)
                    self.last_error = None
                except Exception as exc:  # noqa: BLE001 - recorded and retried next tick
                    self.last_error = f"output {i + 1}: {exc}"

    def _run(self) -> None:
        while not self._stop.wait(self.period_s):
            self.tick()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="meteor-outputs", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        with self._lock:
            for i, cfg in enumerate(self.settings.outputs):
                if cfg.rule != "manual" and self.state[i]:
                    try:
                        self._set(i, False, "operator stopping")
                    except Exception as exc:  # noqa: BLE001 - best effort on shutdown
                        log.warning("could not switch output %d off: %s", i + 1, exc)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "outputs": [{"output": i + 1, "name": c.name, "rule": c.rule,
                             "state": self.state[i], "changed_at": self.changed_at[i]}
                            for i, c in enumerate(self.settings.outputs)],
                "rules": list(RULES), "last_error": self.last_error,
            }
