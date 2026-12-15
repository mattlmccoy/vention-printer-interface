"""Flipped bed layout (spec docs/superpowers/specs/2026-12-14-flipped-bed-design.md).

Flipped: motor 2 (the LEFT cylinder) is the build, motor 1 the feed; the recoater spreads
right -> left and the printhead jets only over the left cylinder. Standard must not change.
"""

import dataclasses

from vention_printer_interface.control.primed_state import plan_fingerprint
from vention_printer_interface.control.print_settings import (
    PrintSettings,
    role_max_mm,
    roles,
)
from vention_printer_interface.control.safety import SafetyLimits

POSITIONS = dict(
    flip_spread_start_mm=250.0,
    flip_spread_end_mm=960.0,
    flip_capture_mm=860.0,
    flip_printhead_end_mm=400.0,
)


def flipped(**kw: object) -> PrintSettings:
    return dataclasses.replace(PrintSettings(), bed_layout="flipped", **POSITIONS, **kw)  # type: ignore[arg-type]


# ---- roles -------------------------------------------------------------------------------------


def test_roles_follow_the_layout() -> None:
    assert roles(PrintSettings()) == (1, 2)
    assert roles(flipped()) == (2, 1)


def test_piston_max_swaps_with_roles() -> None:
    std = dataclasses.replace(PrintSettings(), build_piston_max_mm=72.0, feed_piston_max_mm=80.0)
    assert role_max_mm(std, "build") == 72.0 and role_max_mm(std, "feed") == 80.0
    flp = dataclasses.replace(std, bed_layout="flipped")
    assert role_max_mm(flp, "build") == 80.0 and role_max_mm(flp, "feed") == 72.0


# ---- validation --------------------------------------------------------------------------------


def _flip_reasons(p: PrintSettings) -> list[str]:
    return [r for r in p.validate() if "flip" in r]


def test_flipped_refuses_start_until_positions_are_measured() -> None:
    bare = dataclasses.replace(PrintSettings(), bed_layout="flipped")
    text = " ".join(_flip_reasons(bare))
    for field in POSITIONS:
        assert field in text
    assert _flip_reasons(flipped()) == []
    assert _flip_reasons(PrintSettings()) == []  # standard never asks for them


def test_flipped_heater_needs_its_sweep_positions() -> None:
    p = flipped(heater_enabled=True)
    assert any("flip_heater_start_mm" in r for r in p.validate())
    ok = dataclasses.replace(p, flip_heater_start_mm=820.0, flip_heater_end_mm=900.0)
    assert not any("flip_heater" in r for r in ok.validate())


def test_flipped_printhead_stops_must_be_before_the_jet_end() -> None:
    park = flipped(meteor_control=True, meteor_trigger="force_pd", pd_park_mm=450.0)
    assert any("400" in r and "park" in r.lower() for r in park.validate())
    multi = flipped(n_jet_passes=2, printhead_multipass_return_mm=450.0)
    assert any("multipass" in r.lower() or "return" in r.lower() for r in multi.validate())


def test_bounded_keeps_layout_and_rejects_unknown() -> None:
    lim = SafetyLimits()
    assert PrintSettings.bounded({"bed_layout": "flipped"}, lim).bed_layout == "flipped"
    assert PrintSettings.bounded({"bed_layout": "sideways"}, lim).bed_layout == "standard"
    b = PrintSettings.bounded({"bed_layout": "flipped", "flip_spread_end_mm": 5000.0}, lim)
    assert b.flip_spread_end_mm is not None and b.flip_spread_end_mm <= 972.0
    assert PrintSettings.bounded({}, lim).flip_capture_mm is None


# ---- primed-bed fingerprint --------------------------------------------------------------------


def test_standard_fingerprint_unchanged_and_flipped_differs() -> None:
    # Captured from main (ef5328a) before this change: existing primed beds must stay "ready".
    assert plan_fingerprint(PrintSettings()) == "e6fcc059342b9c4d"
    assert plan_fingerprint(flipped()) != "e6fcc059342b9c4d"
