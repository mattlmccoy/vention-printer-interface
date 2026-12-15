"""Flipped bed layout: the per-layer sequence (spec 2026-12-14-flipped-bed-design.md).

Motor 2 (the LEFT cylinder) is the build, motor 1 the feed. Each layer the recoater spreads
right -> left; right after the spread the build drops the NEXT layer's thickness, so the recoater's
return clears the fresh layer by one layer and the printhead jets on that plane while the recoater
heads home. Every build move stays on the downstroke unless ``flip_reseat_before_jet`` is on.

Science stills: the printed layer is photographed at the START of the next layer, before the feed
rises (no powder in front of the blade), with the camera moves at the recoater's speed limit; the
last printing layer gets one more stop after it. Only the ``post_jet`` stage exists in flipped.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from vention_printer_interface.control.capture_gate import CAPTURE_TIMEOUT_S
from vention_printer_interface.control.print_settings import (
    _PART_DROP_PHASES,
    CAMERA_TRAVEL_SPEED,
    FEED_FLOOR_MM,
    PHASES,
    PRINTHEAD,
    RECOATER,
    AddStep,
    PrintSettings,
    Step,
    _jet_passes,
    role_max_mm,
    roles,
)


def _drop_sequence(plan: PrintSettings) -> list[float]:
    """Thickness of every drop-phase layer, in print order."""
    out: list[float] = []
    for name in PHASES:
        if name in _PART_DROP_PHASES:
            ph = plan.phase(name)
            out += [ph.layer_thickness_mm] * ph.n_layers
    return out


def flipped_layers(out: list[Step], add: AddStep, plan: PrintSettings,
                   feed_start_mm: float | None, height_ref: list[float]) -> tuple[Step, ...]:
    """Emit the flipped layers + finish after ``compile_print``'s shared setup. ``height_ref[0]``
    is the cumulative commanded build height every emitted step records."""
    build, feed = roles(plan)
    if _unmeasured(plan):
        # validate() refuses START with "measure these positions first"; the page (print
        # settings, estimate, feed budget) still compiles, so it shows that instead of a 500.
        return tuple(out)
    assert plan.flip_printhead_end_mm is not None  # _unmeasured() returned False
    jet_plan = dataclasses.replace(plan, printhead_end_mm=plan.flip_printhead_end_mm)
    feed_max = role_max_mm(plan, "feed")
    captures = plan.capture_stages and "post_jet" in plan.capture_stages_enabled
    drops = _drop_sequence(plan)
    drop_idx = -1  # index into ``drops`` of the layer whose space is open
    feed_pos = plan.feed_end_mm if feed_start_mm is None else feed_start_mm
    layer_no = 0
    print_layer = 0
    exhausted = False

    def drop(phase: str, layer: int, mm: float) -> None:
        """One build drop of ``mm`` on the build axis, today's seat/backlash rules."""
        height_ref[0] += mm
        seat = plan.build_backlash_mm
        if plan.absolute_layer_seat:
            add(phase, layer, "seat_part", build, height_ref[0] + seat)
            add(phase, layer, "wait")
            add(phase, layer, "seat_part", build, height_ref[0], "build seat")
            add(phase, layer, "wait")
        else:
            add(phase, layer, "move_rel", build, mm + seat)
            add(phase, layer, "wait")
            if seat > 0:
                add(phase, layer, "move_rel", build, -seat, "build backlash return")
                add(phase, layer, "wait")

    def capture(phase: str, layer: int, of_layer: int, restore: float) -> None:
        add(phase, layer, "set_speed", RECOATER, CAMERA_TRAVEL_SPEED, "camera travel")
        add(phase, layer, "move_abs", RECOATER, plan.flip_capture_mm)
        add(phase, layer, "wait")
        if plan.capture_settle_s > 0:
            add(phase, layer, "dwell", value=plan.capture_settle_s, label="camera settle")
        add(phase, layer, "mark", label="capture:post_jet", print_layer=of_layer)
        add(phase, layer, "await_capture", value=CAPTURE_TIMEOUT_S, label="wait for science still")
        add(phase, layer, "set_speed", RECOATER, restore)

    for name in PHASES:
        if name == "postcoat" and not plan.postcoat_enabled:
            continue
        ph = plan.phase(name)
        if ph.n_layers == 0:
            continue
        add(name, layer_no, "set_speed", build, ph.part_speed)
        add(name, layer_no, "set_accel", build, ph.part_accel)
        add(name, layer_no, "set_speed", feed, ph.feed_speed)
        add(name, layer_no, "set_accel", feed, ph.feed_accel)
        add(name, layer_no, "set_speed", RECOATER, ph.recoater_speed)
        add(name, layer_no, "set_accel", RECOATER, ph.recoater_accel)
        add(name, layer_no, "set_speed", PRINTHEAD, ph.printhead_speed)
        add(name, layer_no, "set_accel", PRINTHEAD, ph.printhead_accel)
        for _idx in range(ph.n_layers):
            if ph.feed_thickness_mm > 0 and feed_pos - ph.feed_thickness_mm <= FEED_FLOOR_MM:
                add(name, layer_no + 1, "move_abs", RECOATER, plan.recoater_home_mm)
                add(name, layer_no + 1, "wait")
                if feed_max - ph.feed_thickness_mm <= FEED_FLOOR_MM:
                    add(name, layer_no + 1, "mark", label="feed_exhausted")
                    exhausted = True
                    break
                add(name, layer_no + 1, "move_abs", feed, feed_max, "lower feed for refill")
                add(name, layer_no + 1, "wait")
                add(name, layer_no + 1, "hold",
                    label="Feed refill: fill the feed with powder to flush, level it, then Resume")
                feed_pos = feed_max
            layer_no += 1
            drop_phase = name in _PART_DROP_PHASES
            add(name, layer_no, "mark", label="layer_start")
            if name == "printing":
                print_layer += 1
                if captures and print_layer > 1:
                    capture(name, layer_no, print_layer - 1, ph.recoater_speed)
            if drop_phase and drop_idx < 0:  # open the very first layer's space
                drop_idx = 0
                drop(name, layer_no, drops[0])
            preload = plan.feed_backlash_mm if ph.feed_thickness_mm > 0 else 0.0
            if preload > 0:
                add(name, layer_no, "move_rel", feed, preload, "feed backlash preload down")
                add(name, layer_no, "wait")
            add(name, layer_no, "move_abs", RECOATER, plan.flip_spread_start_mm)
            add(name, layer_no, "wait")
            if ph.feed_thickness_mm > 0:
                add(name, layer_no, "move_rel", feed, -(ph.feed_thickness_mm + preload), "feed up")
                add(name, layer_no, "wait")
                add(name, layer_no, "dwell", value=plan.settle_s)
                feed_pos -= ph.feed_thickness_mm
            add(name, layer_no, "move_abs", RECOATER, plan.flip_spread_end_mm, "spread")
            add(name, layer_no, "wait")
            plane = height_ref[0]  # the fresh layer's plane, before the next layer's drop
            if drop_phase:
                nxt = drops[drop_idx + 1] if drop_idx + 1 < len(drops) else drops[drop_idx]
                drop_idx += 1
                drop(name, layer_no, nxt)
            if name != "printing":
                add(name, layer_no, "move_abs", RECOATER, plan.recoater_home_mm)
                add(name, layer_no, "wait")
                add(name, layer_no, "mark", label="layer_end")
                continue
            reseat = plan.flip_reseat_before_jet and drop_phase
            if reseat:  # opt-in: back UP to the layer plane for the jet (reverses the piston)
                lowered = height_ref[0]
                height_ref[0] = plane
                add(name, layer_no, "seat_part", build, plane, "re-seat to the layer plane")
                add(name, layer_no, "wait")
            # Recoater home and the jet together: the gantries move apart (end stops on all axes).
            add(name, layer_no, "move_abs", RECOATER, plan.recoater_home_mm)
            _jet_passes(add, jet_plan, name, layer_no, print_layer)
            if reseat:
                height_ref[0] = lowered
                add(name, layer_no, "seat_part", build, lowered, "drop for the next layer")
                add(name, layer_no, "wait")
            if plan.pre_heater_drop_mm > 0:  # as today: drop before heating, raise after
                add(name, layer_no, "move_rel", build, plan.pre_heater_drop_mm, "pre-heater drop")
                add(name, layer_no, "wait")
            if plan.heater_enabled:
                add(name, layer_no, "move_abs", RECOATER, plan.flip_heater_start_mm)
                add(name, layer_no, "wait")
                add(name, layer_no, "heater", value=1.0)
                add(name, layer_no, "set_speed", RECOATER, plan.heater_speed)
                add(name, layer_no, "set_accel", RECOATER, plan.heater_accel)
                add(name, layer_no, "move_abs", RECOATER, plan.flip_heater_end_mm)
                add(name, layer_no, "wait")
                add(name, layer_no, "heater", value=0.0)
                add(name, layer_no, "set_speed", RECOATER, ph.recoater_speed)
                add(name, layer_no, "set_accel", RECOATER, ph.recoater_accel)
            if plan.pre_heater_drop_mm > 0:
                if plan.absolute_layer_seat:
                    add(name, layer_no, "seat_part", build, height_ref[0],
                        "raise to layer (re-seat)")
                else:
                    add(name, layer_no, "move_rel", build, -plan.pre_heater_drop_mm,
                        "raise to layer")
                add(name, layer_no, "wait")
            add(name, layer_no, "mark", label="layer_end")
        if exhausted:
            break
        if name == "printing" and captures and print_layer > 0:
            # the last printed layer's still, before any postcoat buries it
            capture("printing", layer_no, print_layer, plan.printing.recoater_speed)

    if exhausted:
        if plan.meteor_control:
            add("finish", layer_no, "meteor_end", label="stop + clear Meteor job")
        return tuple(out)
    if plan.meteor_control:
        add("finish", layer_no, "meteor_end", label="stop + clear Meteor job")
    add("finish", layer_no, "home", PRINTHEAD)
    add("finish", layer_no, "wait")
    add("finish", layer_no, "home", RECOATER)
    add("finish", layer_no, "wait")
    add("finish", layer_no, "move_abs", build, plan.part_max_mm)
    add("finish", layer_no, "wait")
    return tuple(out)


def _unmeasured(plan: PrintSettings) -> bool:
    """A position the flipped sequence moves to hasn't been measured yet."""
    need = [plan.flip_spread_start_mm, plan.flip_spread_end_mm, plan.flip_capture_mm,
            plan.flip_printhead_end_mm]
    if plan.heater_enabled:
        need += [plan.flip_heater_start_mm, plan.flip_heater_end_mm]
    return any(v is None for v in need)


def flipped_start_blockers(plan: PrintSettings, placement_auto: bool,
                           flipped_placement: bool = False) -> list[str]:
    """START refusals specific to the flipped layout that live outside the plan itself.
    ``flipped_placement``: the flipped layout has its own saved placement (placement is stored
    per bed layout), so automatic placement can put the image over the left cylinder."""
    if plan.bed_layout != "flipped" or not placement_auto or flipped_placement:
        return []
    return ["automatic placement isn't calibrated for the flipped bed (the left cylinder) yet — "
            "print the placement ruler with the flipped layout on (Settings › Calibration › "
            "Placement), or turn automatic placement off"]


def calibration_for_layout(plan: PrintSettings, calibration: Any) -> Any:
    """The camera calibration to register a still with: none in flipped (it was fitted over the
    middle cylinder), so flipped stills are stored raw and marked uncalibrated."""
    return None if plan.bed_layout == "flipped" else calibration


def axis_labels(plan: PrintSettings) -> dict[int, str]:
    """Names for the four motors' positions in capture metadata, by role."""
    build, feed = roles(plan)
    return {build: "build", feed: "feed", 3: "printhead", 4: "recoater"}
