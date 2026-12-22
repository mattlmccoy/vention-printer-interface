"""Print settings and pure compiler (spec §4).

``PrintSettings`` is seeded from the constants in ``vention/python/V1.py`` (the lab's print script).
``compile_print`` turns a plan into a deterministic step list in exactly V1.py's order so the
step machine (``print_controller.py``) never has to know about phases. No IO here.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from vention_printer_interface.control.capture_gate import CAPTURE_TIMEOUT_S
from vention_printer_interface.control.safety import SafetyLimits

# Axis roles from vention/json/configuration.json (drive order) and V1.py lines 63-66.
PART = 1
FEED = 2
PRINTHEAD = 3
RECOATER = 4  # the recoater gantry also carries the IR heater (V1.py HEATER_* use recoater_axis)

PHASES = ("thin_precoat", "printing", "postcoat")
# Usable build-piston (PART) travel FROM HOME, WITH THE BUILD PISTON ATTACHED (the normal case):
# ~72 mm — matching the default part_max_mm below. The bare actuator does ~130 mm (360 mm long − a
# 230 mm dead length; the 2026-09-18 sweep, run without the piston, lost motion ~1:1 above ~134 mm),
# but the attached piston bottoms out at ~72 mm. The 145 mm axis travel_max in safety.py is the hard
# actuator limit; neither reflects the attached range. A build deeper than this silently
# under-builds (the piston hits its stop), so print validation flags it.
PART_USABLE_TRAVEL_MM = 72.0
MAX_LAYERS = 500
MAX_HEATER_PASSES = 10
PURGE_MODES = ("every_pass", "per_layer", "every_n_layers")
# How a Meteor-controlled pass is triggered: the external product-detect input (sensor / MM output),
# or a software product detect (SIG_FORCEPD) sent while the carriage is still parked.
METEOR_TRIGGERS = ("external", "force_pd")
# Return-pass jetting: how the reverse page is triggered. "force_pd_far" = a software product
# detect while stopped at the far end; "none" = Meteor continues from the forward pass (paper Gate).
RETURN_TRIGGERS = ("force_pd_far", "none")
RETURN_TRIGGER_LABEL = "return trigger"
# Step kinds executed by the Meteor Remote API adapter (off the poll thread; see print_controller).
METEOR_STEP_KINDS = ("meteor_arm", "meteor_spit", "meteor_trigger", "meteor_confirm", "meteor_end")
MAX_SPIT_COUNT = 65535  # SIG_SPIT state range
# The three per-layer capture stages, in the order compile_print emits them. capture_stages_enabled
# is a subset of these (#2 per-stage selection); canonical order is always preserved on output.
CAPTURE_STAGE_ORDER = ("pre_jet", "post_jet", "post_heat")


def canonical_capture_stages(value: Any) -> tuple[str, ...]:
    """Filter untrusted input to the valid capture stages, deduped, in canonical order."""
    if not isinstance(value, list | tuple):
        return CAPTURE_STAGE_ORDER
    picked = {v for v in value if v in CAPTURE_STAGE_ORDER}
    return tuple(s for s in CAPTURE_STAGE_ORDER if s in picked)


def _clamp(v: float, lo: float, hi: float) -> float:
    return min(max(float(v), lo), hi)


LAYER_HEIGHT_QUANTUM_MM = 0.1  # the MachineMotion build-piston position-readout floor


def _snap_layer_height(mm: float) -> float:
    """Snap a build-piston layer thickness to the achievable 0.1 mm readout grid. A value between
    quanta (0.05, 0.15, ...) can't be placed OR verified — the readout resolves nothing finer than
    0.1 mm — so it's rounded to the nearest 0.1 mm level, floored at one quantum. A non-positive
    thickness (a disabled phase) is preserved as 0. Mirrors the UI gate (lib/layer_height.ts)."""
    if mm <= 0:
        return 0.0
    tenths = max(1, round(mm / LAYER_HEIGHT_QUANTUM_MM + 1e-9))
    return round(tenths * LAYER_HEIGHT_QUANTUM_MM, 4)


@dataclass(frozen=True)
class PhasePlan:
    """Per-phase settings (V1.py lines 12-45)."""

    layer_thickness_mm: float = 2.0  # build-piston drop per layer
    feed_thickness_mm: float = 2.0  # feed-piston advance per layer (V1.py; distinct from the drop)
    n_layers: int = 1
    part_speed: float = 2.5
    part_accel: float = 15.0
    feed_speed: float = 2.5
    feed_accel: float = 15.0
    printhead_speed: float = 100.0
    printhead_accel: float = 500.0
    recoater_speed: float = 100.0
    recoater_accel: float = 500.0

    @property
    def thickness_mm(self) -> float:
        return self.layer_thickness_mm * self.n_layers

    @classmethod
    def bounded(
        cls, data: dict[str, Any] | None, limits: SafetyLimits, base: PhasePlan
    ) -> PhasePlan:
        d = dict(data or {})

        def num(name: str, default: float) -> float:
            v = d.get(name, default)
            return float(v) if isinstance(v, int | float) else default

        n_layers = d.get("n_layers", base.n_layers)
        n_layers = int(n_layers) if isinstance(n_layers, int | float) else base.n_layers
        return cls(
            layer_thickness_mm=_snap_layer_height(
                _clamp(num("layer_thickness_mm", base.layer_thickness_mm), 0.0, 50.0)
            ),
            feed_thickness_mm=_clamp(
                num("feed_thickness_mm", base.feed_thickness_mm), 0.0, 50.0
            ),
            n_layers=int(_clamp(n_layers, 0, MAX_LAYERS)),
            part_speed=limits.clamp_speed(PART, num("part_speed", base.part_speed)),
            part_accel=limits.clamp_accel(PART, num("part_accel", base.part_accel)),
            feed_speed=limits.clamp_speed(FEED, num("feed_speed", base.feed_speed)),
            feed_accel=limits.clamp_accel(FEED, num("feed_accel", base.feed_accel)),
            printhead_speed=limits.clamp_speed(
                PRINTHEAD, num("printhead_speed", base.printhead_speed)
            ),
            printhead_accel=limits.clamp_accel(
                PRINTHEAD, num("printhead_accel", base.printhead_accel)
            ),
            recoater_speed=limits.clamp_speed(RECOATER, num("recoater_speed", base.recoater_speed)),
            recoater_accel=limits.clamp_accel(RECOATER, num("recoater_accel", base.recoater_accel)),
        )


@dataclass(frozen=True)
class PrintSettings:
    """The whole print (V1.py lines 12-66). Heater is opt-in; V1.py never switched it.

    The thick precoats now live in the priming routine (they fill the runway + part cavity with the
    build piston fixed). The print begins at the thin precoats, where the build piston first drops.
    """

    thin_precoat: PhasePlan = field(
        default_factory=lambda: PhasePlan(
            layer_thickness_mm=0.2, feed_thickness_mm=0.4, n_layers=2
        )
    )
    printing: PhasePlan = field(
        default_factory=lambda: PhasePlan(
            layer_thickness_mm=2.0, feed_thickness_mm=0.4, n_layers=10
        )
    )
    postcoat: PhasePlan = field(
        default_factory=lambda: PhasePlan(
            layer_thickness_mm=5.0, feed_thickness_mm=0.0, n_layers=1
        )
    )
    n_jet_passes: int = 1
    pre_heater_drop_mm: float = 0.0
    postcoat_enabled: bool = True
    # Opt-in build-height fix. When True the build piston is positioned by ABSOLUTE seat_part steps
    # (move_absolute to primed datum + cumulative height, anti-backlash from below) for both the
    # layer descent and the post-heater re-seat, so per-layer error can't accumulate and post-heat
    # rides the corrected plane. False = V1.py-faithful RELATIVE motion (default; instant revert).
    # See the print controller's seat_part handling for the runtime datum offset.
    absolute_layer_seat: bool = False
    feed_end_mm: float = 145.0  # V1.py:48 (pendant says ~151)
    recoater_home_mm: float = 5.0
    recoater_return_mm: float = 350.0  # V1.py precoat recoater return position
    recoater_end_mm: float = 950.0
    heater_home_mm: float = 5.0
    heater_start_mm: float = 425.0  # V1.py heater sweep start
    heater_end_mm: float = 600.0
    printhead_home_mm: float = 5.0
    printhead_end_mm: float = 900.0
    printhead_multipass_return_mm: float = 250.0  # between multipass passes; home only on the last
    printhead_start_mm: float = 250.0  # printhead parks here after setup-home, before layer 1
    # Nozzle purge: firing is external, so this only DWELLS the printhead at printhead_start_mm
    # before a jet pass (a window for the external printhead controller to purge). 0 s = off.
    purge_dwell_s: float = 0.0
    purge_mode: str = "per_layer"  # "every_pass" | "per_layer" | "every_n_layers"
    purge_every_n_layers: int = 5  # used when purge_mode == "every_n_layers"
    # Absolute printhead position (mm) where the nozzle-purge dwell happens. None => fall back to
    # printhead_start_mm (preserves the original behavior of holding at the printhead start).
    purge_position_mm: float | None = None
    # --- Meteor Remote API control (spec 2026-12-08-meteor-remote-api-integration-design.md). OFF
    # by default: the plan compiles exactly as before and MetPrint fires from its hot folder alone.
    # ON: queue the job on Meteor at setup, spit at each purge window (the purge position IS the
    # spittoon), trigger each pass, and CONFIRM the page printed before the next recoat.
    meteor_control: bool = False
    # Paper mode: print on paper — the print moves ONLY the printhead gantry (no piston drop,
    # recoater, feed, heater or recoater camera), runs only the printing layers, and needs no
    # primed bed or feed powder.
    paper_mode: bool = False
    # Return-pass jetting: with an even number of jet passes, jet every second page on the way BACK
    # (Meteor started bidirectional) instead of an empty return + another outbound stroke.
    return_pass_jetting: bool = False
    return_pass_trigger: str = "force_pd_far"
    meteor_trigger: str = "external"  # "external" | "force_pd"
    # force_pd: where the printhead parks, stopped, for every software product detect, so every
    # pass starts counting from the same known position. None = the printhead start.
    pd_park_mm: float | None = None
    spit_count: int = 1500  # fires per nozzle per purge window (Meteor control only); 0 = off
    spit_settle_s: float = 0.2  # hold over the spittoon after a spit (a spit takes count/freq s)
    # Interlayer spits (lab 2026-12-15): between passes the head waits over the spittoon and spits
    # spit_count every spit_interval_s until the next page is armed. 0 = only the purge-window spit.
    spit_interval_s: float = 2.5
    prime_repeats: int = 1  # prime before a pass: spit_count, this many times, spit_settle_s apart
    interlayer_spit_count: int = 1500  # keep-wet spits between layers (every spit_interval_s)
    # Nozzle maintenance during a print: the printhead parks here (reachable for the operator).
    maintenance_position_mm: float = 250.0
    meteor_confirm_timeout_s: float = 30.0  # page must report Printed within this, else FAULT
    part_max_mm: float = 72.0  # final part-cylinder drop position (= part spill-safe depth)
    # Per-piston usable max travel FROM HOME (operator sets it per cylinder by jogging to the stop —
    # see PART_USABLE_TRAVEL_MM). The build limit bounds how deep a build may go (validation); both
    # default to the ~72 mm attached range. Feed assumed the same range as build unless changed.
    build_piston_max_mm: float = PART_USABLE_TRAVEL_MM
    feed_piston_max_mm: float = PART_USABLE_TRAVEL_MM
    heater_speed: float = 50.0
    heater_accel: float = 250.0
    n_heater_passes: int = 1
    heater_enabled: bool = False
    settle_s: float = 0.4  # powder settle after the feed move (was V1.py's arbitrary 1 s); tunable
    # After a printing layer's spread, drop the feed this much BEFORE the printhead passes, so the
    # feed's powder sits below the jet path (2026-12-14: the heads were driven through powder). The
    # next feed-up adds it back, so the net advance per layer is unchanged. 0 = off (the jet then
    # trails the spread concurrently, as before).
    feed_clear_mm: float = 0.5
    # Overlap toggle (Matt 2026-12-22): the printhead pass starts while the recoater is still
    # returning home from the spread (one wait covers both). Skips feed_clear_mm, which has to wait
    # for the spread to finish. Off = every move waits for the one before.
    jet_trails_spread: bool = False
    feed_backlash_mm: float = 0.0  # opt-in: drop the feed this much BEFORE the spread; the
    # post-spread feed-up covers it too (net advance unchanged, approached from below to take slop)
    # Anti-backlash on the BUILD-piston layer drop: overshoot DOWN past the layer target by this
    # much, then return UP to it (net descent = layer_thickness). OFF by default (0): the clean
    # 2026-09-21 confirm sweep (after the settle-race fix) measured ZERO bidirectional backlash on
    # the attached piston at every position — the earlier 0.15 mm "need" was a settle-timing
    # measurement artifact, not real lash. Kept as a knob a future tight cylinder can dial in.
    build_backlash_mm: float = 0.0
    feed_fast_speed: float = 5.0  # V1.py:95 used 1000 mm/s; bounded to the feed limit
    feed_fast_accel: float = 30.0  # V1.py:96 used 500
    # Heater-exposure model inputs (spec §8; consumed by heater_model.exposure).
    target_carbon_wt: float = 0.15
    part_area_mm2: float = 900.0
    powder_density_g_cm3: float = 1.01
    ink_carbon_wt: float = 0.25
    ipa_dhvap_j_g: float = 663.0
    heater_section_power_w: float = 75.0
    # When True, compile_print emits capture:pre_jet / capture:post_jet / capture:post_heat marks
    # at the commissioned overhead pose in each printing layer for the vision package to key stage
    # captures off of. OFF by default until the camera and capture pose are commissioned.
    capture_stages: bool = False
    # Which of the three stage marks compile_print emits when capture_stages is on (#2 per-stage
    # selection). Default = all three (so enabling captures behaves exactly as before). An operator
    # can trim this to capture just 1 or 2 stages and save disk. Canonical stage order is preserved.
    capture_stages_enabled: tuple[str, ...] = CAPTURE_STAGE_ORDER
    # Overhead science camera rides the recoater gantry. When >0 (and capture_stages on), the
    # per-layer capture drives the recoater to this ABSOLUTE pose (centered over the bed), dwells
    # capture_settle_s to let vibration settle, then shoots — imaging the freshly printed layer at
    # the constant recoat plane (so scale/focus don't drift across the build). 0 = fixed camera:
    # emit the capture mark in place, no capture move (the original behaviour).
    capture_recoater_mm: float = 0.0
    capture_settle_s: float = 0.3
    # Matt 2026-12-21: with an overhead pose, the build drops this far after jetting so the camera
    # move (and the recoater's run out to the spread start) never crosses the fresh green layer at
    # the print plane. It seats back up to the next layer plane once the recoater is out at the
    # spread start. 0 = off (the recoater crosses the part at the plane, as before).
    capture_clearance_mm: float = 1.0
    # Bed layout (spec 2026-12-14-flipped-bed-design.md). "flipped": motor 2 (the LEFT cylinder)
    # is the build and motor 1 the feed; the recoater spreads right -> left and the printhead jets
    # only over the left cylinder. The flip_* positions are measured by jogging; a flipped print
    # refuses START until they are set. "standard" ignores them entirely.
    bed_layout: str = "standard"
    flip_spread_start_mm: float | None = None  # recoater, right of the (new) feed
    flip_spread_end_mm: float | None = None  # recoater, past the left cylinder (overflow catch)
    flip_capture_mm: float | None = None  # recoater, camera over the left cylinder
    flip_printhead_end_mm: float | None = None  # printhead, end of the jet pass past the left cyl.
    flip_heater_start_mm: float | None = None  # recoater, heater sweep over the left cylinder
    flip_heater_end_mm: float | None = None
    flip_reseat_before_jet: bool = False  # re-seat UP to the layer plane before jetting (backlash)

    @property
    def total_thickness_mm(self) -> float:
        postcoat = self.postcoat.thickness_mm if self.postcoat_enabled else 0.0
        return self.thin_precoat.thickness_mm + self.printing.thickness_mm + postcoat

    @property
    def total_layers(self) -> int:
        postcoat = self.postcoat.n_layers if self.postcoat_enabled else 0
        return self.thin_precoat.n_layers + self.printing.n_layers + postcoat

    def phase(self, name: str) -> PhasePlan:
        return {
            "thin_precoat": self.thin_precoat,
            "printing": self.printing,
            "postcoat": self.postcoat,
        }[name]

    def validate(self, limits: SafetyLimits | None = None) -> list[str]:
        """Printability + travel checks (V1.py:74-78). Empty list = valid."""
        lim = limits or SafetyLimits()
        reasons: list[str] = []
        if self.total_thickness_mm > self.feed_end_mm:
            reasons.append(
                f"total thickness {self.total_thickness_mm:.1f} mm exceeds feed travel "
                f"{self.feed_end_mm:.1f} mm (V1.py printability check)"
            )
        deepest_part_mm = max(self.total_thickness_mm, self.part_max_mm)
        build_max = role_max_mm(self, "build")
        if deepest_part_mm > build_max:
            reasons.append(
                f"build reaches {deepest_part_mm:.1f} mm but the build piston's max travel is "
                f"{build_max:.1f} mm from home — it stops there, so the part would "
                f"not finish (silent under-build)"
            )
        for name in PHASES:
            # A disabled postcoat is dropped from the compiled plan and excluded from the totals,
            # so its degenerate fields must not raise a validation reason.
            if name == "postcoat" and not self.postcoat_enabled:
                continue
            ph = self.phase(name)
            if ph.n_layers > 0 and ph.layer_thickness_mm <= 0:
                reasons.append(f"{name}.layer_thickness_mm must be > 0 when n_layers > 0")
        positions = {
            "feed_end_mm": (FEED, self.feed_end_mm),
            "recoater_home_mm": (RECOATER, self.recoater_home_mm),
            "recoater_end_mm": (RECOATER, self.recoater_end_mm),
            "heater_home_mm": (RECOATER, self.heater_home_mm),
            "heater_end_mm": (RECOATER, self.heater_end_mm),
            "printhead_home_mm": (PRINTHEAD, self.printhead_home_mm),
            "printhead_end_mm": (PRINTHEAD, self.printhead_end_mm),
            "printhead_multipass_return_mm": (PRINTHEAD, self.printhead_multipass_return_mm),
            "printhead_start_mm": (PRINTHEAD, self.printhead_start_mm),
        }
        for label, (axis, value) in positions.items():
            lo, hi = lim.travel_min[axis], lim.travel_max[axis]
            if not lo <= value <= hi:
                reasons.append(f"{label}={value} outside axis {axis} travel [{lo}, {hi}]")
        if self.total_layers == 0:
            reasons.append("no layers to print")
        if self.meteor_control and self.meteor_trigger not in METEOR_TRIGGERS:
            reasons.append(f"meteor_trigger must be one of {METEOR_TRIGGERS}")
        if self.return_pass_jetting:
            if not self.meteor_control:
                reasons.append("jetting on the return pass needs Meteor control")
            if self.n_jet_passes < 2 or self.n_jet_passes % 2:
                reasons.append("jetting on the return pass needs an even number of jet passes "
                               "(page 1 out, page 2 back)")
        jet_end = self.printhead_end_mm
        if self.bed_layout == "flipped":
            reasons += self._flip_reasons()
            jet_end = self.flip_printhead_end_mm if self.flip_printhead_end_mm is not None \
                else self.printhead_end_mm
        if self.meteor_control and self.meteor_trigger == "force_pd":
            park = pd_park_position(self)
            if park >= jet_end:
                reasons.append(
                    f"the software-PD park ({park:g} mm) must be before the end of the jet pass "
                    f"({jet_end:g} mm): the image is counted from there")
        return reasons

    def _flip_reasons(self) -> list[str]:
        """Flipped-layout checks: every position it moves to must be measured (never invented),
        and printhead stops must come before the flipped jet end."""
        need = ["flip_spread_start_mm", "flip_spread_end_mm", "flip_capture_mm",
                "flip_printhead_end_mm"]
        if self.paper_mode:  # only the printhead moves on paper
            need = ["flip_printhead_end_mm"]
        elif self.heater_enabled:
            need += ["flip_heater_start_mm", "flip_heater_end_mm"]
        missing = [f for f in need if getattr(self, f) is None]
        out: list[str] = []
        if missing:
            out.append("flipped bed: measure these positions first (jog the axis, then set it): "
                       + ", ".join(missing))
        end = self.flip_printhead_end_mm
        if end is not None and self.n_jet_passes > 1 \
                and self.printhead_multipass_return_mm >= end:
            out.append(f"flipped bed: the multipass return ({self.printhead_multipass_return_mm:g}"
                       f" mm) must be before the flipped jet end (flip_printhead_end_mm {end:g})")
        return out

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PrintSettings:
        d = dict(data)
        d.pop("capture_hold_s", None)  # removed in 0.49.0; older saved settings still carry it
        base = cls()
        if "capture_stages_enabled" in d:  # asdict() emits a list; keep the field a tuple
            d["capture_stages_enabled"] = tuple(d["capture_stages_enabled"])
        thin = PhasePlan(**d.pop("thin_precoat")) if "thin_precoat" in d else base.thin_precoat
        printing = PhasePlan(**d.pop("printing")) if "printing" in d else base.printing
        postcoat = PhasePlan(**d.pop("postcoat")) if "postcoat" in d else base.postcoat
        return cls(
            thin_precoat=thin,
            printing=printing,
            postcoat=postcoat,
            **d,
        )

    @classmethod
    def bounded(cls, data: dict[str, Any] | None, limits: SafetyLimits) -> PrintSettings:
        """Build a plan from untrusted input, clamping every field into limits (tighten-only)."""
        base = cls()
        d = dict(data or {})

        def num(name: str, default: float) -> float:
            v = d.get(name, default)
            return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else default

        def opt_pos(axis: int, name: str) -> float | None:
            """A measured flipped-layout position: absent/None stays unmeasured (None)."""
            v = d.get(name)
            if not isinstance(v, int | float) or isinstance(v, bool):
                return None
            return limits.clamp_position(axis, float(v))

        passes = d.get("n_heater_passes", base.n_heater_passes)
        passes = int(passes) if isinstance(passes, int | float) else base.n_heater_passes
        jet_passes = d.get("n_jet_passes", base.n_jet_passes)
        jet_passes = int(jet_passes) if isinstance(jet_passes, int | float) else base.n_jet_passes
        p_mode = d.get("purge_mode", base.purge_mode)
        p_mode = p_mode if p_mode in PURGE_MODES else base.purge_mode
        p_every = d.get("purge_every_n_layers", base.purge_every_n_layers)
        p_every = int(p_every) if isinstance(p_every, int | float) else base.purge_every_n_layers
        trig = d.get("meteor_trigger", base.meteor_trigger)
        trig = trig if trig in METEOR_TRIGGERS else base.meteor_trigger
        spits = d.get("spit_count", base.spit_count)
        spits = (
            int(spits)
            if isinstance(spits, int | float) and not isinstance(spits, bool)
            else base.spit_count
        )
        park_raw = d.get("pd_park_mm", base.pd_park_mm)
        park = (
            limits.clamp_position(PRINTHEAD, float(park_raw))
            if isinstance(park_raw, int | float) and not isinstance(park_raw, bool)
            else None
        )
        p_pos_raw = d.get("purge_position_mm", base.purge_position_mm)
        # None keeps the printhead_start_mm fallback; a set value is clamped like other positions.
        p_pos = (
            limits.clamp_position(PRINTHEAD, float(p_pos_raw))
            if isinstance(p_pos_raw, int | float) and not isinstance(p_pos_raw, bool)
            else None
        )
        return cls(
            thin_precoat=PhasePlan.bounded(d.get("thin_precoat"), limits, base.thin_precoat),
            printing=PhasePlan.bounded(d.get("printing"), limits, base.printing),
            postcoat=PhasePlan.bounded(d.get("postcoat"), limits, base.postcoat),
            n_jet_passes=int(_clamp(jet_passes, 1, 10)),
            pre_heater_drop_mm=_clamp(
                num("pre_heater_drop_mm", base.pre_heater_drop_mm), 0.0, 50.0
            ),
            postcoat_enabled=bool(d.get("postcoat_enabled", base.postcoat_enabled)),
            absolute_layer_seat=bool(d.get("absolute_layer_seat", base.absolute_layer_seat)),
            jet_trails_spread=bool(d.get("jet_trails_spread", base.jet_trails_spread)),
            feed_end_mm=limits.clamp_position(FEED, num("feed_end_mm", base.feed_end_mm)),
            recoater_home_mm=limits.clamp_position(
                RECOATER, num("recoater_home_mm", base.recoater_home_mm)
            ),
            recoater_return_mm=limits.clamp_position(
                RECOATER, num("recoater_return_mm", base.recoater_return_mm)
            ),
            recoater_end_mm=limits.clamp_position(
                RECOATER, num("recoater_end_mm", base.recoater_end_mm)
            ),
            heater_home_mm=limits.clamp_position(
                RECOATER, num("heater_home_mm", base.heater_home_mm)
            ),
            heater_start_mm=limits.clamp_position(
                RECOATER, num("heater_start_mm", base.heater_start_mm)
            ),
            heater_end_mm=limits.clamp_position(RECOATER, num("heater_end_mm", base.heater_end_mm)),
            printhead_home_mm=limits.clamp_position(
                PRINTHEAD, num("printhead_home_mm", base.printhead_home_mm)
            ),
            printhead_end_mm=limits.clamp_position(
                PRINTHEAD, num("printhead_end_mm", base.printhead_end_mm)
            ),
            printhead_multipass_return_mm=limits.clamp_position(
                PRINTHEAD, num("printhead_multipass_return_mm", base.printhead_multipass_return_mm)
            ),
            maintenance_position_mm=limits.clamp_position(
                PRINTHEAD, num("maintenance_position_mm", base.maintenance_position_mm)
            ),
            printhead_start_mm=limits.clamp_position(
                PRINTHEAD, num("printhead_start_mm", base.printhead_start_mm)
            ),
            part_max_mm=limits.clamp_position(PART, num("part_max_mm", base.part_max_mm)),
            build_piston_max_mm=limits.clamp_position(
                PART, num("build_piston_max_mm", base.build_piston_max_mm)
            ),
            feed_piston_max_mm=limits.clamp_position(
                FEED, num("feed_piston_max_mm", base.feed_piston_max_mm)
            ),
            bed_layout=str(d["bed_layout"]) if d.get("bed_layout") in BED_LAYOUTS else "standard",
            flip_spread_start_mm=opt_pos(RECOATER, "flip_spread_start_mm"),
            flip_spread_end_mm=opt_pos(RECOATER, "flip_spread_end_mm"),
            flip_capture_mm=opt_pos(RECOATER, "flip_capture_mm"),
            flip_printhead_end_mm=opt_pos(PRINTHEAD, "flip_printhead_end_mm"),
            flip_heater_start_mm=opt_pos(RECOATER, "flip_heater_start_mm"),
            flip_heater_end_mm=opt_pos(RECOATER, "flip_heater_end_mm"),
            flip_reseat_before_jet=bool(d.get("flip_reseat_before_jet", False)),
            heater_speed=limits.clamp_speed(RECOATER, num("heater_speed", base.heater_speed)),
            heater_accel=limits.clamp_accel(RECOATER, num("heater_accel", base.heater_accel)),
            n_heater_passes=int(_clamp(passes, 0, MAX_HEATER_PASSES)),
            heater_enabled=bool(d.get("heater_enabled", base.heater_enabled)),
            settle_s=_clamp(num("settle_s", base.settle_s), 0.0, 30.0),
            feed_backlash_mm=_clamp(num("feed_backlash_mm", base.feed_backlash_mm), 0.0, 50.0),
            feed_clear_mm=_clamp(num("feed_clear_mm", base.feed_clear_mm), 0.0, 5.0),
            build_backlash_mm=_clamp(num("build_backlash_mm", base.build_backlash_mm), 0.0, 5.0),
            purge_dwell_s=_clamp(num("purge_dwell_s", base.purge_dwell_s), 0.0, 60.0),
            purge_mode=p_mode,
            purge_every_n_layers=int(_clamp(p_every, 1, MAX_LAYERS)),
            purge_position_mm=p_pos,
            meteor_control=bool(d.get("meteor_control", base.meteor_control)),
            paper_mode=bool(d.get("paper_mode", base.paper_mode)),
            return_pass_jetting=bool(d.get("return_pass_jetting", base.return_pass_jetting)),
            return_pass_trigger=(
                d["return_pass_trigger"] if d.get("return_pass_trigger") in RETURN_TRIGGERS
                else base.return_pass_trigger
            ),
            meteor_trigger=trig,
            pd_park_mm=park,
            spit_count=int(_clamp(spits, 0, MAX_SPIT_COUNT)),
            spit_settle_s=_clamp(num("spit_settle_s", base.spit_settle_s), 0.0, 30.0),
            spit_interval_s=_clamp(num("spit_interval_s", base.spit_interval_s), 0.0, 60.0),
            prime_repeats=int(_clamp(num("prime_repeats", base.prime_repeats), 1, 10)),
            interlayer_spit_count=int(_clamp(
                num("interlayer_spit_count", base.interlayer_spit_count), 0, MAX_SPIT_COUNT)),
            meteor_confirm_timeout_s=_clamp(
                num("meteor_confirm_timeout_s", base.meteor_confirm_timeout_s), 1.0, 600.0
            ),
            feed_fast_speed=limits.clamp_speed(FEED, num("feed_fast_speed", base.feed_fast_speed)),
            feed_fast_accel=limits.clamp_accel(FEED, num("feed_fast_accel", base.feed_fast_accel)),
            target_carbon_wt=_clamp(
                num("target_carbon_wt", base.target_carbon_wt), 0.0, 0.95
            ),
            part_area_mm2=_clamp(num("part_area_mm2", base.part_area_mm2), 1e-6, 1e6),
            powder_density_g_cm3=_clamp(
                num("powder_density_g_cm3", base.powder_density_g_cm3), 1e-6, 1e3
            ),
            ink_carbon_wt=_clamp(num("ink_carbon_wt", base.ink_carbon_wt), 0.0, 0.95),
            ipa_dhvap_j_g=_clamp(num("ipa_dhvap_j_g", base.ipa_dhvap_j_g), 1e-6, 1e5),
            heater_section_power_w=_clamp(
                num("heater_section_power_w", base.heater_section_power_w), 1e-6, 1e5
            ),
            capture_stages=bool(d.get("capture_stages", base.capture_stages)),
            capture_stages_enabled=(
                canonical_capture_stages(d["capture_stages_enabled"])
                if "capture_stages_enabled" in d
                else base.capture_stages_enabled
            ),
            capture_recoater_mm=_clamp(
                num("capture_recoater_mm", base.capture_recoater_mm), 0.0, base.recoater_end_mm
            ),
            capture_settle_s=_clamp(num("capture_settle_s", base.capture_settle_s), 0.0, 10.0),
            capture_clearance_mm=_clamp(
                num("capture_clearance_mm", base.capture_clearance_mm), 0.0, 10.0
            ),
        )


@dataclass(frozen=True)
class Step:
    """One primitive action. kind: home_all | home | set_speed | set_accel | move_abs | move_rel |
    wait | dwell | heater | mark, or a Meteor kind (METEOR_STEP_KINDS: meteor_arm | meteor_spit |
    meteor_trigger | meteor_confirm | meteor_end). `value` is mm, mm/s, mm/s^2, seconds, 1/0 for
    heater, the spit count for meteor_spit, or the timeout (s) for meteor_confirm."""

    index: int
    phase: str
    layer: int
    kind: str
    axis: int | None = None
    value: float | None = None
    label: str = ""
    part_height_mm: float = 0.0
    # For printing-phase capture marks: the 1-based PRINTING layer index (excludes precoats). The
    # `layer` above is the absolute layer_no; the CAD slice + layer labels key off this. Else None.
    print_layer: int | None = None
    # Meteor trigger/confirm: which jet pass of the layer (0-based). A job with m pages per layer
    # prints page (print_layer - 1) * m + pass_no + 1 on this pass.
    pass_no: int | None = None


BED_LAYOUTS = ("standard", "flipped")
CAMERA_TRAVEL_SPEED = 400.0  # recoater hard cap; the controller clamps it to the operator's limit


def roles(plan: PrintSettings) -> tuple[int, int]:
    """(build_axis, feed_axis): standard (1, 2); flipped (2, 1) — the left cylinder builds."""
    return (FEED, PART) if plan.bed_layout == "flipped" else (PART, FEED)


def role_max_mm(plan: PrintSettings, role: str) -> float:
    """Usable travel of the cylinder playing ``role`` ("build" | "feed"). The two max fields are
    set per MOTOR in Settings > Pistons (build_piston_max_mm = motor 1, feed_piston_max_mm =
    motor 2), so flipping the roles swaps which one each role uses."""
    motor_max = {PART: plan.build_piston_max_mm, FEED: plan.feed_piston_max_mm}
    build_axis, feed_axis = roles(plan)
    return motor_max[build_axis if role == "build" else feed_axis]


def pd_park_position(plan: PrintSettings) -> float:
    """Where the printhead parks for a software product detect: pd_park_mm, else the printhead
    start."""
    return plan.pd_park_mm if plan.pd_park_mm is not None else plan.printhead_start_mm


def interlayer_spits(plan: PrintSettings) -> bool:
    """Spit every spit_interval_s while the head waits between passes (Meteor control only)."""
    return plan.meteor_control and plan.interlayer_spit_count > 0 and plan.spit_interval_s > 0


def printhead_rest(plan: PrintSettings) -> float:
    """Where the head waits after a layer's last pass: over the spittoon when it spits between
    layers (so it can keep the nozzles wet), else home."""
    return purge_position(plan) if interlayer_spits(plan) else plan.printhead_home_mm


def purge_position(plan: PrintSettings) -> float:
    """Where the purge/spit window holds the printhead: purge_position_mm when set, else the
    printhead start. Under Meteor control this is the spittoon the spit interlock checks against."""
    if plan.purge_position_mm is None:
        return plan.printhead_start_mm
    # Matt 2026-12-21: the head never reaches 0 mm mid-print, so a 0 spittoon skipped every auto
    # spit. Nothing below the printhead home is used: the move and the spit interlock both get home.
    return max(plan.purge_position_mm, plan.printhead_home_mm)


# The feed piston's hard floor (script FEED_HOME_POS): a feed advance that would carry the running
# feed position to or below this cannot supply another layer, so the compiler stops (see below).
FEED_FLOOR_MM = 0.0

# Precoat-style phases lay a cover layer only: spread -> feed advance -> recoater return to 350.
# thin_precoat drops the part one nominal layer; postcoat is a post-job cover pass that holds the
# part fixed (the FINISH drives part->max). The thick precoats now live in the priming routine.
_PRECOAT_PHASES = ("thin_precoat", "postcoat")
# Phases that drop the build piston one layer (grow the part height).
_PART_DROP_PHASES = ("thin_precoat", "printing")
# Mechanical slop couples the build piston's direction of travel to the print-plane position
# (~1 mm). The plane repeats as long as the piston never reverses: priming's settle drop starts it
# on the downstroke and every layer drop stays there (Matt, 2026-12-12). So imaged layers no longer
# get an UP-seat (the 2026-09 CAPTURE_SEAT_MM reversed the piston every layer).


def compile_print(plan: PrintSettings, feed_start_mm: float | None = None) -> tuple[Step, ...]:
    """Compile a plan into the faithful async-lab-script step sequence (fidelity spec 2026-09-10).

    Primed start: setup homes the two gantries ONLY (printhead, recoater); the part and feed pistons
    start from the captured primed bed, so no piston home and no feed pre-position move are emitted.
    Deterministic and unit-tested cycle-by-cycle against the script (``test_print_settings.py``).

    ``feed_start_mm`` is how much powder the feed column REALLY holds at start (the feed piston's
    referenced depth below flush). The feed-exhaustion guard counts down from it, so the print stops
    safely when the powder runs out instead of pushing the feed piston up past the bed. ``None``
    keeps the historical assumption of a full column (``plan.feed_end_mm``) — used only for
    previews/estimates, never when the real position is known (see ``control/feed_budget.py``).
    """
    if plan.paper_mode:
        if plan.bed_layout == "flipped" and plan.flip_printhead_end_mm is not None:
            plan = dataclasses.replace(plan, printhead_end_mm=plan.flip_printhead_end_mm)
        return _compile_paper(plan)
    out: list[Step] = []
    height = 0.0
    # The flipped compiler owns its own running height; it reads/writes it through this cell.
    height_ref: list[float] = [0.0]

    def add(
        phase: str,
        layer: int,
        kind: str,
        axis: int | None = None,
        value: float | None = None,
        label: str = "",
        print_layer: int | None = None,
        pass_no: int | None = None,
    ) -> None:
        h = height_ref[0] if plan.bed_layout == "flipped" else height
        out.append(Step(len(out), phase, layer, kind, axis, value, label, h, print_layer,
                        pass_no))

    # --- SETUP (primed start): home GANTRIES ONLY, then an initial safe profile. No piston home,
    # no home_all, no feed pre-position move (the pistons are already at the primed bed). Each phase
    # overrides these profiles before it moves, so the setup profile is only the start state.
    _emit_setup(add, plan)
    if plan.bed_layout == "flipped":
        from vention_printer_interface.control.flipped_compile import flipped_layers
        return flipped_layers(out, add, plan, feed_start_mm, height_ref)

    # Running feed position: starts at the primed feed column top (feed_end_mm) and drops by each
    # feed advance. Mirrors the script's ``current_feed_pos`` guard: when the next advance would
    # reach/cross FEED_FLOOR the powder cannot supply another layer. The feed holds at most
    # feed_piston_max_mm (~84 mm), so a tall job can't fit in one fill: the print parks the
    # recoater, lowers the feed to its max and PAUSES for a refill, then carries on (2026-12-14).
    # Only when even a full feed can't supply one layer does it mark "feed_exhausted" and stop.
    feed_pos = plan.feed_end_mm if feed_start_mm is None else feed_start_mm

    layer_no = 0
    print_layer = 0  # 1-based index of printing-phase layers (for the nozzle-purge schedule)
    exhausted = False
    feed_lowered = 0.0  # feed_clear_mm drops not yet recovered by a feed-up
    cleared = 0.0  # how far the part still sits below its plane after a camera-clearance drop
    for name in PHASES:
        if name == "postcoat" and not plan.postcoat_enabled:
            continue
        ph = plan.phase(name)
        if ph.n_layers == 0:
            continue
        # Per-phase speeds/accels for all four axes (as the script sets at each stage boundary).
        add(name, layer_no, "set_speed", PART, ph.part_speed)
        add(name, layer_no, "set_accel", PART, ph.part_accel)
        add(name, layer_no, "set_speed", FEED, ph.feed_speed)
        add(name, layer_no, "set_accel", FEED, ph.feed_accel)
        add(name, layer_no, "set_speed", PRINTHEAD, ph.printhead_speed)
        add(name, layer_no, "set_accel", PRINTHEAD, ph.printhead_accel)
        add(name, layer_no, "set_speed", RECOATER, ph.recoater_speed)
        add(name, layer_no, "set_accel", RECOATER, ph.recoater_accel)
        for _idx in range(ph.n_layers):
            # Feed-exhaustion guard (checked before this layer commits any motion): if the feed
            # advance this layer needs would reach/cross the floor, stop before spreading.
            if ph.feed_thickness_mm > 0 and feed_pos - ph.feed_thickness_mm <= FEED_FLOOR_MM:
                add(name, layer_no + 1, "move_abs", RECOATER, plan.recoater_home_mm)
                add(name, layer_no + 1, "wait")
                if plan.feed_piston_max_mm - ph.feed_thickness_mm <= FEED_FLOOR_MM:
                    add(name, layer_no + 1, "mark", label="feed_exhausted")
                    exhausted = True
                    break
                add(name, layer_no + 1, "move_abs", FEED, plan.feed_piston_max_mm,
                    "lower feed for refill")
                add(name, layer_no + 1, "wait")
                add(name, layer_no + 1, "hold",
                    label="Feed refill: fill the feed with powder to flush, level it, then Resume")
                feed_pos = plan.feed_piston_max_mm
                feed_lowered = 0.0  # the absolute move replaced any clearance drop
            if (name == "printing" and print_layer == 0 and plan.capture_stages
                    and "post_jet" in plan.capture_stages_enabled
                    and plan.capture_recoater_mm > 0):
                # Matt 2026-12-16: every recoat of a science print follows a stop at the capture
                # position and a still (layers 2+ get it from the previous post-jet still). Printed
                # layer 1 gets one of the precoated bed, tagged to the last precoat layer.
                _capture_stop(add, plan, name, layer_no, "post_jet", None)
            layer_no += 1
            if name in _PART_DROP_PHASES:
                height += ph.layer_thickness_mm

            add(name, layer_no, "mark", label="layer_start")
            # 1) PART DROP — thin_precoat & printing only (postcoat holds the part fixed). V1.py
            # drops the build piston FIRST, before the recoater repositions or the feed advances.
            # Opt-in anti-backlash: overshoot the drop DOWN by build_backlash_mm, then return UP to
            # the layer target, so the drop is always approached from one side (takes up slop;
            # the piston sweep proved this removes the drop/double interlayer scatter). Net descent
            # stays layer_thickness. build_backlash_mm = 0 keeps the single V1.py move.
            preload = plan.feed_backlash_mm if ph.feed_thickness_mm > 0 else 0.0

            if cleared > 0:
                # The last layer's part still sits below its plane (camera clearance): the
                # recoater goes out to the spread start over it FIRST, then the piston seats up
                # to this layer's plane, so the blade never crosses the green part at the plane.
                _reposition(add, plan, name, layer_no, preload)
                if name in _PART_DROP_PHASES:
                    _drop_part(add, plan, name, layer_no, ph, height, cleared)
                elif plan.absolute_layer_seat:
                    add(name, layer_no, "seat_part", PART, height, "seat up after camera")
                    add(name, layer_no, "wait")
                else:
                    add(name, layer_no, "move_rel", PART, -cleared, "seat up after camera")
                    add(name, layer_no, "wait")
                cleared = 0.0
            else:
                # Downstroke only by default; build_backlash_mm > 0 is the opt-in up-return.
                if name in _PART_DROP_PHASES:
                    _drop_part(add, plan, name, layer_no, ph, height, 0.0)
                # 2) REPOSITION — recoater past the feed piston out to the far end, so it can
                # spread on the way back. Optional anti-backlash: drop the feed a little BEFORE
                # this move (keeps nozzles clear of powder; the feed-up then approaches from
                # below, taking up slop).
                _reposition(add, plan, name, layer_no, preload)

            # 3) FEED ADVANCE — every phase incl. printing (the feed piston is the powder supply).
            # Net advance stays feed_thickness; the up move also undoes the preload drop.
            if ph.feed_thickness_mm > 0:
                add(name, layer_no, "move_rel", FEED,
                    -(ph.feed_thickness_mm + preload + feed_lowered), "feed up")
                feed_lowered = 0.0
                add(name, layer_no, "wait")
                add(name, layer_no, "dwell", value=plan.settle_s)  # script's time.sleep(1)
                feed_pos -= ph.feed_thickness_mm

            # 4) PRECOAT RETURN vs PRINT.
            if name in _PRECOAT_PHASES:
                add(name, layer_no, "move_abs", RECOATER, plan.recoater_return_mm)  # 350, not home
                add(name, layer_no, "wait")
                add(name, layer_no, "mark", label="layer_end")
                continue

            # ---- printing ----
            print_layer += 1
            cap_stages = plan.capture_stages_enabled if plan.capture_stages else ()

            def add_capture(
                stage: str,
                phase: str = name,
                absolute_layer: int = layer_no,
                printing_layer: int = print_layer,
            ) -> None:
                _capture_stop(add, plan, phase, absolute_layer, stage, printing_layer)

            if "pre_jet" in cap_stages:
                # Stop during the 950 -> home spreading return when the calibrated camera reaches
                # the bed. The image is pre-jet; the remaining spread and jet then resume together.
                add_capture("pre_jet")
            # Concurrent jet + retract: recoater retracts home WHILE the printhead jets; ONE wait
            # covers both moves (the first printhead move's wait).
            add(name, layer_no, "move_abs", RECOATER, plan.recoater_home_mm)
            if plan.feed_clear_mm > 0 and not plan.jet_trails_spread:
                # spread done, feed dropped, THEN the printhead passes
                add(name, layer_no, "wait")
                add(name, layer_no, "move_rel", FEED, plan.feed_clear_mm, "feed clear of printhead")
                add(name, layer_no, "wait")
                feed_lowered += plan.feed_clear_mm
            _jet_passes(add, plan, name, layer_no, print_layer)
            if (plan.capture_clearance_mm > 0 and plan.capture_recoater_mm > 0
                    and {"post_jet", "post_heat"} & set(cap_stages)):
                # Matt 2026-12-21: drop clear of the fresh layer before the camera move, which
                # otherwise drags the recoater over the green part at the print plane.
                add(name, layer_no, "move_rel", PART, plan.capture_clearance_mm, "camera clearance")
                add(name, layer_no, "wait")
                cleared = plan.capture_clearance_mm
            if "post_jet" in cap_stages:
                add_capture("post_jet")
            if plan.pre_heater_drop_mm > 0:  # drop before heating (net descent stays one layer)
                add(name, layer_no, "move_rel", PART, plan.pre_heater_drop_mm, "pre-heater drop")
                add(name, layer_no, "wait")
                if cleared > 0:
                    cleared += plan.pre_heater_drop_mm
            if plan.heater_enabled:
                # Heater sweep 425 -> 600 with a slow-follow recoater profile, then restore.
                add(name, layer_no, "move_abs", RECOATER, plan.heater_start_mm)  # 425
                add(name, layer_no, "wait")
                add(name, layer_no, "heater", value=1.0)
                add(name, layer_no, "set_speed", RECOATER, plan.heater_speed)
                add(name, layer_no, "set_accel", RECOATER, plan.heater_accel)
                add(name, layer_no, "move_abs", RECOATER, plan.heater_end_mm)  # 600
                add(name, layer_no, "wait")
                add(name, layer_no, "heater", value=0.0)
                add(name, layer_no, "set_speed", RECOATER, ph.recoater_speed)  # restore
                add(name, layer_no, "set_accel", RECOATER, ph.recoater_accel)
            reseat = (plan.absolute_layer_seat and name in _PART_DROP_PHASES
                      and plan.pre_heater_drop_mm > 0)
            if cleared > 0:
                pass  # stays dropped: the next layer seats up once the recoater is out at 950
            elif reseat:
                # Absolute re-seat to the layer plane AFTER the clearance drop/heat, whatever the
                # pre-heater drop did: the piston comes UP from the deeper drop to the exact
                # abs height (from below), so height and post-heat plane are corrected each layer
                # regardless of drop-cycle lash. Supersedes the relative raise.
                add(name, layer_no, "seat_part", PART, height, "raise to layer (re-seat)")
                add(name, layer_no, "wait")
            elif plan.pre_heater_drop_mm > 0:  # raise back -> net descent is exactly one layer
                add(
                    name, layer_no, "move_rel", PART, -plan.pre_heater_drop_mm, "raise to layer"
                )
                add(name, layer_no, "wait")
            # NO end-of-layer recoater reposition. The recoater stays where the spread (home) or the
            # heater sweep (600) left it, and repositions out to the spread start (950) at the NEXT
            # layer's START -- AFTER that layer's anti-backlash feed preload. Parking it at 950 here
            # made the next layer's preload land too late (recoater already at 950); the feed must
            # drop BEFORE the recoater moves out. (Precoat layers return to 350 above.)
            if "post_heat" in cap_stages:
                add_capture("post_heat")
            add(name, layer_no, "mark", label="layer_end")
        if exhausted:
            break

    if exhausted:
        # Terminal stop: the recoater is already parked home and the fault is marked. Do NOT drive
        # the part to max after an unexpected feed-out; leave the finish to operator intervention.
        if plan.meteor_control:
            add("finish", layer_no, "meteor_end", label="stop + clear Meteor job")
        return tuple(out)

    # --- FINISH: home the gantries, then drive the part cylinder to its max travel.
    if plan.meteor_control:
        add("finish", layer_no, "meteor_end", label="stop + clear Meteor job")
    add("finish", layer_no, "home", PRINTHEAD)
    add("finish", layer_no, "wait")
    add("finish", layer_no, "home", RECOATER)
    add("finish", layer_no, "wait")
    add("finish", layer_no, "move_abs", PART, plan.part_max_mm)
    add("finish", layer_no, "wait")
    return tuple(out)


AddStep = Callable[..., None]


def _drop_part(add: AddStep, plan: PrintSettings, name: str, layer_no: int, ph: PhasePlan,
               height: float, already: float) -> None:
    """A layer's build move. ``already`` = mm the part already sits below the old plane (a camera
    clearance), so the relative move still nets exactly one layer."""
    seat = plan.build_backlash_mm
    if plan.absolute_layer_seat:
        # ABSOLUTE: seat_part carries the cumulative commanded height; the controller moves the
        # piston to (primed datum + height). Overshoot to height+seat (down), then return to the
        # exact height (up) so it seats from below. No accumulation.
        add(name, layer_no, "seat_part", PART, height + seat)  # overshoot, absolute
        add(name, layer_no, "wait")
        add(name, layer_no, "seat_part", PART, height, "build seat")  # up to target
        add(name, layer_no, "wait")
        return
    add(name, layer_no, "move_rel", PART, ph.layer_thickness_mm + seat - already)
    add(name, layer_no, "wait")
    if seat > 0:
        add(name, layer_no, "move_rel", PART, -seat, "build backlash return")
        add(name, layer_no, "wait")


def _reposition(add: AddStep, plan: PrintSettings, name: str, layer_no: int,
                preload: float) -> None:
    """Recoater out past the feed to the spread start; the optional feed backlash preload drops
    the feed first (the feed-up then approaches from below, taking up slop)."""
    if preload > 0:
        add(name, layer_no, "move_rel", FEED, preload, "feed backlash preload down")
        add(name, layer_no, "wait")
    add(name, layer_no, "move_abs", RECOATER, plan.recoater_end_mm)
    add(name, layer_no, "wait")


def _capture_stop(add: AddStep, plan: PrintSettings, phase: str, absolute_layer: int,
                  stage: str, printing_layer: int | None) -> None:
    """Put the recoater-mounted camera at its calibrated pose and hold through the asynchronous
    browser exposure. A zero pose preserves fixed-camera operation (no move)."""
    if plan.capture_recoater_mm > 0:
        add(phase, absolute_layer, "move_abs", RECOATER, plan.capture_recoater_mm)
        add(phase, absolute_layer, "wait")
        if plan.capture_settle_s > 0:
            add(phase, absolute_layer, "dwell", value=plan.capture_settle_s,
                label="camera settle")
    add(phase, absolute_layer, "mark", label=f"capture:{stage}", print_layer=printing_layer)
    # Hold until the operator has STORED this still (or the timeout), so the carriage never leaves
    # the pose mid-capture. Returns at once when nothing is capturing. (A fixed capture_hold_s
    # dwell used to precede this; removed 2026-12-14.)
    add(phase, absolute_layer, "await_capture", value=CAPTURE_TIMEOUT_S,
        label="wait for science still")


def _emit_setup(add: AddStep, plan: PrintSettings) -> None:
    """Primed-start setup: home the two gantries only, set a base profile on all four axes (the
    build role gets the part profile, the feed role the feed profile), queue the Meteor job."""
    build_axis, feed_axis = roles(plan)
    add("setup", 0, "home", PRINTHEAD)
    add("setup", 0, "wait")
    add("setup", 0, "home", RECOATER)
    add("setup", 0, "wait")
    base = plan.thin_precoat  # a representative base profile for all four axes
    add("setup", 0, "set_speed", build_axis, base.part_speed)
    add("setup", 0, "set_accel", build_axis, base.part_accel)
    add("setup", 0, "set_speed", feed_axis, base.feed_speed)
    add("setup", 0, "set_accel", feed_axis, base.feed_accel)
    add("setup", 0, "set_speed", RECOATER, base.recoater_speed)
    add("setup", 0, "set_accel", RECOATER, base.recoater_accel)
    add("setup", 0, "set_speed", PRINTHEAD, base.printhead_speed)
    add("setup", 0, "set_accel", PRINTHEAD, base.printhead_accel)
    # No printhead park: after homing it stays home (5). Parking it mid-bed (e.g. 250) would sit it
    # right in the recoater's spread path and block coating. The pistons stay at the primed bed.
    if plan.meteor_control:
        # Queue the sliced job on Meteor (pages 1..N) and start its queue before any powder moves:
        # an unreachable/rejecting Meteor faults the print here, not after a wasted recoat.
        add("setup", 0, "meteor_arm", label="queue job on Meteor")


def _jet_passes(add: AddStep, plan: PrintSettings, name: str, layer_no: int,
                print_layer: int) -> None:
    """One printing layer's jet passes: per pass, the purge/spit window (by the purge schedule),
    then (Meteor control) the page trigger, the jet move to printhead_end_mm, the Printed
    confirm, and the return. Shared by the powder print and paper mode so both fire identically."""
    # Nozzle-purge schedule (firing is external; we only DWELL at the purge position so the
    # printhead can fire): every pass, once per layer, or every N printing layers.
    spit_on = plan.meteor_control and plan.spit_count > 0
    purge_on = plan.purge_dwell_s > 0 or spit_on
    purge_every_pass = purge_on and plan.purge_mode == "every_pass"
    purge_first_pass = purge_on and (
        plan.purge_mode == "per_layer"
        or (
            plan.purge_mode == "every_n_layers"
            and (print_layer - 1) % max(plan.purge_every_n_layers, 1) == 0
        )
    )
    # Where the purge dwell holds the printhead: purge_position_mm when set, else the printhead
    # start position (original behavior). Multipass shuttles the printhead back only to
    # printhead_multipass_return_mm between passes (saves travel), home on the LAST pass.
    purge_pos = purge_position(plan)
    if plan.return_pass_jetting and plan.meteor_control:
        _jet_passes_there_and_back(add, plan, name, layer_no, print_layer, spit_on,
                                   purge_every_pass, purge_first_pass, purge_pos)
        return
    for pass_no in range(plan.n_jet_passes):
        if purge_every_pass or (purge_first_pass and pass_no == 0):
            add(name, layer_no, "move_abs", PRINTHEAD, purge_pos)
            add(name, layer_no, "wait")
            if spit_on:
                _prime_spits(add, plan, name, layer_no, print_layer)
            if plan.purge_dwell_s > 0:
                add(name, layer_no, "dwell", value=plan.purge_dwell_s, label="nozzle purge")
        if plan.meteor_control:
            park: float | None = None
            if plan.meteor_trigger == "force_pd":
                # Software PD: park at ONE known position for every pass, so the image is always
                # counted from the same place (the executor checks it's there).
                park = pd_park_position(plan)
                add(name, layer_no, "move_abs", PRINTHEAD, park, "PD park")
                add(name, layer_no, "wait")
            # Arm this pass's page while the carriage is still parked: with force_pd the product
            # detect fires now and printing starts Image X ENCODER px later, so network latency
            # cannot move the image.
            add(name, layer_no, "meteor_trigger", PRINTHEAD if park is not None else None,
                park, "trigger page", print_layer=print_layer, pass_no=pass_no)
        add(name, layer_no, "move_abs", PRINTHEAD, plan.printhead_end_mm)
        add(name, layer_no, "wait")
        if plan.meteor_control:
            # Handshake: the page must report Printed, else FAULT before the next recoat (a missed
            # trigger stops here instead of shifting every later page).
            add(name, layer_no, "meteor_confirm", value=plan.meteor_confirm_timeout_s,
                label="confirm page printed", print_layer=print_layer, pass_no=pass_no)
        last = pass_no == plan.n_jet_passes - 1
        back = printhead_rest(plan) if last else plan.printhead_multipass_return_mm
        add(name, layer_no, "move_abs", PRINTHEAD, back)
        add(name, layer_no, "wait")


def _purge_window(add: AddStep, plan: PrintSettings, name: str, layer_no: int, print_layer: int,
                  spit_on: bool, purge_pos: float) -> None:
    add(name, layer_no, "move_abs", PRINTHEAD, purge_pos)
    add(name, layer_no, "wait")
    if spit_on:
        _prime_spits(add, plan, name, layer_no, print_layer)
    if plan.purge_dwell_s > 0:
        add(name, layer_no, "dwell", value=plan.purge_dwell_s, label="nozzle purge")


def _prime_spits(add: AddStep, plan: PrintSettings, name: str, layer_no: int,
                 print_layer: int) -> None:
    """Prime before a pass: spit_count per nozzle, prime_repeats times, spit_settle_s apart.
    Position-gated: the executor re-checks the head is over the spittoon before each firing,
    so it can never spit on the bed."""
    for _ in range(max(1, plan.prime_repeats)):
        add(name, layer_no, "meteor_spit", PRINTHEAD, float(plan.spit_count), "spit",
            print_layer=print_layer)
        if plan.spit_settle_s > 0:
            add(name, layer_no, "dwell", value=plan.spit_settle_s, label="spit settle")


def _jet_passes_there_and_back(add: AddStep, plan: PrintSettings, name: str, layer_no: int,
                               print_layer: int, spit_on: bool, purge_every_pass: bool,
                               purge_first_pass: bool, purge_pos: float) -> None:
    """Return-pass jetting: pages go in pairs — the even pass jets OUT (start -> end), the odd pass
    jets BACK (end -> start) instead of an empty return plus another outbound stroke. Meteor prints
    the reverse stroke because the job is started bidirectional. The reverse page's trigger is a
    software PD while stopped at the far end ("force_pd_far") or none ("none")."""
    force = plan.meteor_trigger == "force_pd"
    back_to = pd_park_position(plan) if force else plan.printhead_start_mm
    for pass_no in range(plan.n_jet_passes):
        if pass_no % 2 == 0:  # ---- out
            if purge_every_pass or (purge_first_pass and pass_no == 0):
                _purge_window(add, plan, name, layer_no, print_layer, spit_on, purge_pos)
            park: float | None = None
            if plan.meteor_trigger == "force_pd":
                park = pd_park_position(plan)
                add(name, layer_no, "move_abs", PRINTHEAD, park, "PD park")
                add(name, layer_no, "wait")
            add(name, layer_no, "meteor_trigger", PRINTHEAD if park is not None else None,
                park, "trigger page", print_layer=print_layer, pass_no=pass_no)
            add(name, layer_no, "move_abs", PRINTHEAD, plan.printhead_end_mm)
            add(name, layer_no, "wait")
        else:  # ---- back
            if plan.return_pass_trigger == "force_pd_far":
                add(name, layer_no, "meteor_trigger", PRINTHEAD, plan.printhead_end_mm,
                    RETURN_TRIGGER_LABEL, print_layer=print_layer, pass_no=pass_no)
            add(name, layer_no, "move_abs", PRINTHEAD, back_to, "return jet")
            add(name, layer_no, "wait")
        add(name, layer_no, "meteor_confirm", value=plan.meteor_confirm_timeout_s,
            label="confirm page printed", print_layer=print_layer, pass_no=pass_no)
    add(name, layer_no, "move_abs", PRINTHEAD, printhead_rest(plan))
    add(name, layer_no, "wait")


def _compile_paper(plan: PrintSettings) -> tuple[Step, ...]:
    """Paper mode: only the printhead gantry moves. Home the printhead, (Meteor) queue the job,
    then for each PRINTING layer run the same jet passes as a powder print; finish by stopping
    the Meteor job and homing the printhead. No pistons, recoater, feed, heater or camera moves,
    and no precoat/postcoat layers (there is no powder)."""
    out: list[Step] = []

    def add(phase: str, layer: int, kind: str, axis: int | None = None,
            value: float | None = None, label: str = "", print_layer: int | None = None,
            pass_no: int | None = None) -> None:
        out.append(Step(len(out), phase, layer, kind, axis, value, label, 0.0, print_layer,
                        pass_no))

    ph = plan.printing
    add("setup", 0, "home", PRINTHEAD)
    add("setup", 0, "wait")
    add("setup", 0, "set_speed", PRINTHEAD, ph.printhead_speed)
    add("setup", 0, "set_accel", PRINTHEAD, ph.printhead_accel)
    if plan.meteor_control:
        add("setup", 0, "meteor_arm", label="queue job on Meteor")
    for i in range(ph.n_layers):
        layer = i + 1
        add("printing", layer, "mark", label="layer_start")
        _jet_passes(add, plan, "printing", layer, layer)
        add("printing", layer, "mark", label="layer_end")
    if plan.meteor_control:
        add("finish", ph.n_layers, "meteor_end", label="stop + clear Meteor job")
    add("finish", ph.n_layers, "home", PRINTHEAD)
    add("finish", ph.n_layers, "wait")
    return tuple(out)


# Homing speeds (mm/s) from vention/json/configuration.json; travel from safety.TRAVEL_MM.
_HOMING = {PART: 68.8, FEED: 68.8, PRINTHEAD: 66.3, RECOATER: 66.3}
_TRAVEL = {PART: 145.0, FEED: 145.0, PRINTHEAD: 970.0, RECOATER: 972.0}


def estimate_duration_s(plan: PrintSettings, min_wait_s: float = 0.5) -> float:
    """Rough wall-clock estimate: constant-velocity moves at the commanded speed, dwells, and
    homing at the configured homing speed; acceleration is ignored (mirrored in the UI)."""
    speed = {PART: 5.0, FEED: 5.0, PRINTHEAD: 100.0, RECOATER: 100.0}
    pos = dict.fromkeys(speed, 0.0)
    total = 0.0
    pending = 0.0
    for step in compile_print(plan):
        if step.kind == "home" and step.axis is not None:
            # primed start homes only gantries; charge ~half that axis's travel at its homing speed
            pending = max(pending, _TRAVEL[step.axis] / _HOMING[step.axis] * 0.5)
        elif step.kind == "set_speed" and step.axis is not None:
            speed[step.axis] = max(float(step.value or 0.1), 0.1)
        elif step.kind in ("move_abs", "move_rel") and step.axis is not None:
            target = (
                float(step.value or 0.0)
                if step.kind == "move_abs"
                else pos[step.axis] + float(step.value or 0.0)
            )
            pending = max(pending, abs(target - pos[step.axis]) / speed[step.axis])
            pos[step.axis] = target
        elif step.kind == "wait":
            total += max(pending, min_wait_s)
            pending = 0.0
        elif step.kind == "dwell":
            total += float(step.value or 0.0)
    return round(total + pending, 1)
