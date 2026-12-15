"""Priming = job SETUP (spec §6): build piston UP (flush), feed piston DOWN to open a powder
cavity, HOLD for the operator to load powder, then the THICK PRECOATS that fill the runway and the
build-piston cavity. The build piston is FIXED throughout the thick precoats (backfill) — the thin
precoats, where the build piston first drops, are the start of the Print routine. Never homes a
piston.

Sign conventions: part/feed move_abs to a SMALL value = UP/flush, LARGE = DOWN; a feed move_rel of a
NEGATIVE amount advances the feed piston UP (supplies powder), matching compile_print.
Defaults are calibration-pending starting points, not validated values.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any

from vention_printer_interface.control.print_settings import (
    FEED,
    PART,
    RECOATER,
    PrintSettings,
    Step,
    roles,
)
from vention_printer_interface.control.safety import SafetyLimits

MAX_THICK_PRECOATS = 20


MAX_SETTLE_DROP_MM = 5.0

def _clamp(v: float, lo: float, hi: float) -> float:
    return min(max(float(v), lo), hi)


@dataclass(frozen=True)
class PrimingSettings:
    part_top_mm: float = 0.0
    feed_cavity_mm: float = 30.0
    # Recoater moves to START (950, past the feed piston at the far end) then SPREADS across to END
    # (350), dragging powder over the build. Start > end because the recoater homes RIGHT.
    level_recoat_start_mm: float = 950.0
    level_recoat_end_mm: float = 350.0
    n_thick_precoats: int = 3
    thick_feed_mm: float = 7.0
    part_speed: float = 2.5
    part_accel: float = 15.0
    feed_speed: float = 2.5
    feed_accel: float = 15.0
    recoater_speed: float = 100.0
    recoater_accel: float = 500.0
    settle_s: float = 1.0
    # After raising the build piston, drop it this much so it is loaded DOWNWARD — the direction
    # every print layer drop moves. Mechanical slop couples the piston's last direction of travel to
    # the print plane (~1 mm, 2026-12-11): without this the print's first drop flipped direction,
    # sank the plane and short-shotted the first precoat. 0 = off.
    settle_drop_mm: float = 1.0

    def validate(self, limits: SafetyLimits | None = None) -> list[str]:
        lim = limits or SafetyLimits()
        reasons: list[str] = []
        checks = (
            ("part_top_mm", PART, self.part_top_mm),
            ("feed_cavity_mm", FEED, self.feed_cavity_mm),
            ("level_recoat_end_mm", RECOATER, self.level_recoat_end_mm),
            ("level_recoat_start_mm", RECOATER, self.level_recoat_start_mm),
        )
        for label, axis, v in checks:
            lo, hi = lim.travel_min[axis], lim.travel_max[axis]
            if not lo <= v <= hi:
                reasons.append(f"{label}={v} outside axis {axis} travel [{lo}, {hi}]")
        if self.n_thick_precoats <= 0:
            reasons.append("n_thick_precoats must be > 0")
        if self.part_top_mm + self.settle_drop_mm > lim.travel_max[PART]:
            reasons.append(
                f"settle drop {self.settle_drop_mm} mm below part_top_mm={self.part_top_mm} is "
                f"past build piston travel ({lim.travel_max[PART]})"
            )
        return reasons

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PrimingSettings:
        fields = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in fields})

    @classmethod
    def bounded(cls, data: dict[str, Any] | None, limits: SafetyLimits) -> PrimingSettings:
        base = cls()
        d = dict(data or {})

        def num(name: str) -> float:
            v = d.get(name, getattr(base, name))
            if isinstance(v, int | float) and not isinstance(v, bool):
                return float(v)
            return float(getattr(base, name))

        passes = d.get("n_thick_precoats", base.n_thick_precoats)
        passes = int(passes) if isinstance(passes, int | float) else base.n_thick_precoats
        return cls(
            part_top_mm=limits.clamp_position(PART, num("part_top_mm")),
            feed_cavity_mm=limits.clamp_position(FEED, num("feed_cavity_mm")),
            level_recoat_end_mm=limits.clamp_position(RECOATER, num("level_recoat_end_mm")),
            level_recoat_start_mm=limits.clamp_position(RECOATER, num("level_recoat_start_mm")),
            n_thick_precoats=int(_clamp(passes, 1, MAX_THICK_PRECOATS)),
            thick_feed_mm=_clamp(num("thick_feed_mm"), 0.0, 50.0),
            part_speed=limits.clamp_speed(PART, num("part_speed")),
            part_accel=limits.clamp_accel(PART, num("part_accel")),
            feed_speed=limits.clamp_speed(FEED, num("feed_speed")),
            feed_accel=limits.clamp_accel(FEED, num("feed_accel")),
            recoater_speed=limits.clamp_speed(RECOATER, num("recoater_speed")),
            recoater_accel=limits.clamp_accel(RECOATER, num("recoater_accel")),
            settle_s=_clamp(num("settle_s"), 0.0, 30.0),
            settle_drop_mm=_clamp(num("settle_drop_mm"), 0.0, MAX_SETTLE_DROP_MM),
        )


def compile_priming_setup(s: PrimingSettings, limits: SafetyLimits,
                          plan: PrintSettings | None = None) -> tuple[Step, ...]:
    """Position pistons -> HOLD for the powder load -> THICK PRECOATS that fill the runway and the
    part cavity. Each thick precoat spreads powder across the bed and advances the feed piston; the
    build piston NEVER moves (it stays fixed to backfill). The spread IS the leveling — there is no
    separate level step. Never homes a piston."""
    out: list[Step] = []
    flipped = plan is not None and plan.bed_layout == "flipped"
    build_ax, feed_ax = roles(plan) if plan is not None else (PART, FEED)
    # Flipped: spread right -> left with the measured flipped positions (validated before START).
    rc_start = plan.flip_spread_start_mm if flipped and plan and plan.flip_spread_start_mm \
        is not None else s.level_recoat_start_mm
    rc_end = plan.flip_spread_end_mm if flipped and plan and plan.flip_spread_end_mm \
        is not None else s.level_recoat_end_mm

    def add(kind: str, axis: int | None = None, value: float | None = None,
            label: str = "") -> None:
        out.append(Step(len(out), "setup", 0, kind, axis, value, label, 0.0))

    add("set_speed", build_ax, limits.clamp_speed(build_ax, s.part_speed))
    add("set_accel", build_ax, limits.clamp_accel(build_ax, s.part_accel))
    add("set_speed", feed_ax, limits.clamp_speed(feed_ax, s.feed_speed))
    add("set_accel", feed_ax, limits.clamp_accel(feed_ax, s.feed_accel))
    add("set_speed", RECOATER, limits.clamp_speed(RECOATER, s.recoater_speed))
    add("set_accel", RECOATER, limits.clamp_accel(RECOATER, s.recoater_accel))

    # 1) Home BOTH pistons UP to 0 (flush), then drop the feed to the set cavity distance.
    add("move_abs", build_ax, s.part_top_mm, "build piston up")
    add("wait")
    if s.settle_drop_mm > 0:  # load the piston downward, the print's drop direction
        add("move_abs", build_ax, s.part_top_mm + s.settle_drop_mm, "build piston settle drop")
        add("wait")
    add("move_abs", feed_ax, 0.0, "feed piston up")
    add("wait")
    add("move_abs", feed_ax, s.feed_cavity_mm, "feed piston down (open powder cavity)")
    add("wait")
    # 2) Park the recoater at the start (left of the feed piston) BEFORE the powder load, so it is
    # out of the way and positioned to sweep across on the first spread.
    add("move_abs", RECOATER, rc_start, "recoater to start (left of feed)")
    add("wait")
    add("hold", None, None, "Load powder into the feed cavity, then Resume")
    # 3) Fill, N times, in the SAME order as the manual level step: recoater to start (past the feed
    # piston) -> feed up (raise powder ABOVE the bed BEFORE spreading) -> spread across. The build
    # piston stays FIXED (backfill); the feed advance supplies the powder; it first drops in print.
    for i in range(s.n_thick_precoats):
        add("move_abs", RECOATER, rc_start, "recoater to start (past feed)")
        add("wait")
        # the first coat also fills the settle drop's extra depth
        feed = s.thick_feed_mm + (s.settle_drop_mm if i == 0 else 0.0)
        add("move_rel", feed_ax, -feed, "feed up — supply powder")  # build FIXED
        add("wait")
        add("move_abs", RECOATER, rc_end, "spread across the bed")
        add("wait")
        add("dwell", value=s.settle_s)
    add("mark", label="priming_done")
    return tuple(out)
