"""Position-gated, event-driven spit scheduling.

MetPrint's own auto-spit is purely time based (``AutoSpitSeconds``) and has no idea where the
carriage is, so it can spit binder onto the powder bed. Here the *operator* decides: a spit is only
issued when (a) a policy says the nozzles are due and (b) the printhead axis is physically parked
over the spittoon according to the motion controller. The PrintEngine executes it via
``SetSignalReq(SIG_SPIT)``.

Policy triggers (any one makes a spit due):
- ``every_n_layers``   -- before the first jet pass of every Nth printing layer
- ``max_idle_s``       -- time since the head last fired (recoat + heater sweep can be long)
- ``max_travel_mm``    -- printhead travel since last spit (long passes dry the nozzle plate)
- ``before_first_pass``-- always prime before the first printed layer of a build

Spit duration is ``count / frequency`` (e.g. 500 fires at 9 kHz = 56 ms), so the dwell the
choreography already holds at the purge position is ample.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field


class SpitInterlockError(RuntimeError):
    """Refused: the printhead is not over the spittoon."""


@dataclass
class SpitPolicy:
    enabled: bool = True
    count: int = 200  # fires per nozzle, 1..65535
    frequency_hz: int | None = None  # None = leave Meteor's TickleFreqHz (9000 in your cfg)
    every_n_layers: int | None = 1
    max_idle_s: float | None = 20.0
    max_travel_mm: float | None = None
    before_first_pass: bool = True
    spittoon_mm: float = 5.0  # printhead-axis position of the spittoon (mm)
    position_tolerance_mm: float = 2.0
    waveform: int = 0  # 0 = printing WF; 1..100 = spit WF (Xaar, not mid-job)

    def validate(self) -> None:
        if not 1 <= self.count <= 65535:
            raise ValueError("count must be 1..65535")
        if self.frequency_hz is not None and not 82 <= self.frequency_hz <= 100_000:
            raise ValueError("frequency_hz must be 82..100000 (FPGA limits)")
        if self.every_n_layers is not None and self.every_n_layers < 1:
            raise ValueError("every_n_layers must be >= 1")

    @property
    def duration_s(self) -> float:
        return self.count / float(self.frequency_hz or 9000)


@dataclass
class SpitRecord:
    t: float
    layer: int | None
    reason: str
    count: int
    position_mm: float


@dataclass
class SpitScheduler:
    policy: SpitPolicy
    spit_fn: Callable[[int, int], object]  # (count, waveform) -> Meteor call
    position_fn: Callable[[], float]  # printhead axis position, mm
    clock: Callable[[], float] = time.monotonic
    history: list[SpitRecord] = field(default_factory=list)
    _last_fire: float | None = None
    _travel_mm: float = 0.0
    _layers_since: int = 0
    _primed: bool = False

    # ---- bookkeeping fed by the choreography
    def note_fired(self) -> None:
        """A jet pass just printed: the nozzles were exercised."""
        self._last_fire = self.clock()

    def note_travel(self, mm: float) -> None:
        self._travel_mm += abs(mm)

    def note_layer(self) -> None:
        self._layers_since += 1

    # ---- decision
    def due(self) -> str | None:
        p = self.policy
        if not p.enabled:
            return None
        if p.before_first_pass and not self._primed:
            return "prime before first pass"
        if p.every_n_layers and self._layers_since >= p.every_n_layers:
            return f"{self._layers_since} layer(s) since last spit"
        if p.max_idle_s is not None and self._last_fire is not None:
            idle = self.clock() - self._last_fire
            if idle >= p.max_idle_s:
                return f"idle {idle:.1f}s >= {p.max_idle_s:.1f}s"
        if p.max_travel_mm is not None and self._travel_mm >= p.max_travel_mm:
            return f"travel {self._travel_mm:.0f}mm >= {p.max_travel_mm:.0f}mm"
        return None

    def check_position(self) -> float:
        pos = self.position_fn()
        if abs(pos - self.policy.spittoon_mm) > self.policy.position_tolerance_mm:
            raise SpitInterlockError(
                f"printhead at {pos:.2f} mm, spittoon at {self.policy.spittoon_mm:.2f} "
                f"+/- {self.policy.position_tolerance_mm} mm -- refusing to spit onto the bed"
            )
        return pos

    def spit_now(self, reason: str, layer: int | None = None) -> SpitRecord:
        pos = self.check_position()
        self.spit_fn(self.policy.count, self.policy.waveform)
        rec = SpitRecord(time.time(), layer, reason, self.policy.count, pos)
        self.history.append(rec)
        self._primed = True
        self._layers_since = 0
        self._travel_mm = 0.0
        self._last_fire = self.clock()
        return rec

    def spit_if_due(self, layer: int | None = None) -> SpitRecord | None:
        reason = self.due()
        return self.spit_now(reason, layer) if reason else None
