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


# ---- Task 2: flipped print sequence ------------------------------------------------------------

from vention_printer_interface.control.print_settings import (  # noqa: E402
    CAMERA_TRAVEL_SPEED,
    FEED,
    PART,
    PRINTHEAD,
    RECOATER,
    PhasePlan,
    compile_print,
)


def flipped_plan(n_print: int = 2, **kw: object) -> PrintSettings:
    base = PrintSettings()
    p = dataclasses.replace(
        base,
        thin_precoat=dataclasses.replace(base.thin_precoat, n_layers=0),
        printing=dataclasses.replace(base.printing, n_layers=n_print, layer_thickness_mm=0.1,
                                     feed_thickness_mm=0.3),
        postcoat_enabled=False,
        heater_enabled=False,
        capture_stages=False,
        bed_layout="flipped",
        **POSITIONS,  # type: ignore[arg-type]
    )
    return dataclasses.replace(p, **kw)  # type: ignore[arg-type]


def k(steps: tuple) -> list[tuple]:  # type: ignore[type-arg]
    return [(s.kind, s.axis, s.value) for s in steps]


def test_flipped_moves_the_build_on_motor_2_and_feeds_motor_1() -> None:
    steps = compile_print(flipped_plan())
    build = [s for s in steps if s.kind in ("move_rel", "seat_part") and s.axis == FEED]
    feed = [s for s in steps if s.kind == "move_rel" and s.axis == PART]
    assert build and all((s.value or 0) > 0 for s in build)  # motor 2 only ever drops
    assert feed and all((s.value or 0) < 0 for s in feed)  # motor 1 only ever feeds up


def test_flipped_layer_order() -> None:
    p = flipped_plan()
    ks = [(s.kind, s.axis, s.value) for s in compile_print(p) if s.layer == 2]
    start = ks.index(("move_abs", RECOATER, 250.0))
    feed_up = next(i for i, x in enumerate(ks) if x[:2] == ("move_rel", PART))
    spread = ks.index(("move_abs", RECOATER, 960.0))
    drop = next(i for i, x in enumerate(ks) if x[:2] == ("move_rel", FEED))
    back = ks.index(("move_abs", RECOATER, p.recoater_home_mm))
    assert start < feed_up < spread < drop < back
    assert ks[back + 1] == ("move_abs", PRINTHEAD, 400.0)  # jet issued with the return


def test_flipped_jet_ends_past_the_left_cylinder() -> None:
    ks = k(compile_print(flipped_plan()))
    assert ("move_abs", PRINTHEAD, 900.0) not in ks
    assert ks.count(("move_abs", PRINTHEAD, 400.0)) == 2
    rp = flipped_plan(meteor_control=True, return_pass_jetting=True, n_jet_passes=2)
    assert ("move_abs", PRINTHEAD, 900.0) not in k(compile_print(rp))


def test_flipped_total_descent_is_every_layer_plus_one() -> None:
    base = flipped_plan(n_print=3)
    p = dataclasses.replace(base, thin_precoat=PhasePlan(
        layer_thickness_mm=0.2, feed_thickness_mm=0.6, n_layers=2))
    steps = compile_print(p)
    drops = [s.value or 0.0 for s in steps if s.kind == "move_rel" and s.axis == FEED]
    assert abs(sum(drops) - 0.8) < 1e-9  # 2x0.2 + 3x0.1 + the last layer's clearance 0.1
    ks = k(steps)
    first_drop = next(i for i, x in enumerate(ks) if x[:2] == ("move_rel", FEED))
    assert first_drop < ks.index(("move_abs", RECOATER, 960.0))  # opened before the first spread


def test_flipped_captures_lag_one_layer_and_finish_with_the_last() -> None:
    p = flipped_plan(n_print=3, capture_stages=True, capture_stages_enabled=("post_jet",))
    steps = compile_print(p)
    marks = [(i, s) for i, s in enumerate(steps) if s.label == "capture:post_jet"]
    assert [s.print_layer for _, s in marks] == [1, 2, 3]
    for (i, s), layer in zip(marks[:2], (2, 3), strict=True):
        assert s.layer == layer  # print layer k is photographed at the start of layer k+1
        feed_up = next(j for j in range(i, len(steps))
                       if steps[j].kind == "move_rel" and steps[j].axis == PART)
        assert i < feed_up
    last_end = max(i for i, s in enumerate(steps) if s.label == "layer_end")
    assert marks[2][0] > last_end
    for i, _ in marks:
        prior = [s for s in steps[:i] if s.kind == "set_speed" and s.axis == RECOATER]
        assert prior[-1].value == CAMERA_TRAVEL_SPEED
        after = next(s for s in steps[i:] if s.kind == "set_speed" and s.axis == RECOATER)
        assert after.value == p.printing.recoater_speed or marks[-1][0] == i


def test_flipped_heater_sweeps_the_left_cylinder() -> None:
    p = flipped_plan(heater_enabled=True, flip_heater_start_mm=820.0, flip_heater_end_mm=900.0)
    ks = k(compile_print(p))
    assert ("move_abs", RECOATER, 820.0) in ks and ("move_abs", RECOATER, 900.0) in ks
    assert ("move_abs", RECOATER, p.heater_start_mm) not in ks
    assert ("heater", None, 1.0) in ks and ("heater", None, 0.0) in ks


def test_flipped_refill_lowers_the_feed_on_motor_1() -> None:
    p = flipped_plan(n_print=5, feed_end_mm=1.0, printing=dataclasses.replace(
        flipped_plan().printing, n_layers=5, feed_thickness_mm=0.4))
    steps = compile_print(p)
    hold = next(i for i, s in enumerate(steps) if s.kind == "hold")
    lower = steps[hold - 2]
    assert (lower.kind, lower.axis, lower.value) == ("move_abs", PART, role_max_mm(p, "feed"))
    assert len([s for s in steps if s.label == "layer_end"]) == 5


def test_standard_ignores_flip_fields() -> None:
    plain = PrintSettings()
    with_flips = dataclasses.replace(plain, **POSITIONS, flip_heater_start_mm=1.0,  # type: ignore[arg-type]
                                     flip_heater_end_mm=2.0, flip_reseat_before_jet=True)
    full = [(s.kind, s.axis, s.value, s.label) for s in compile_print(plain)]
    assert full == [(s.kind, s.axis, s.value, s.label) for s in compile_print(with_flips)]


def test_flipped_paper_mode_jets_only_over_the_left_cylinder() -> None:
    ks = k(compile_print(flipped_plan(paper_mode=True)))
    assert ("move_abs", PRINTHEAD, 400.0) in ks
    assert ("move_abs", PRINTHEAD, 900.0) not in ks


# ---- Task 3: flipped priming -------------------------------------------------------------------

from vention_printer_interface.control.priming import (  # noqa: E402
    PrimingSettings,
    compile_priming_setup,
)


def test_flipped_priming_raises_motor_2_and_feeds_from_motor_1() -> None:
    s = PrimingSettings()
    steps = compile_priming_setup(s, SafetyLimits(), flipped())
    ks = k(steps)
    first_piston = next(x for x in ks if x[0] in ("move_abs", "move_rel") and x[1] in (PART, FEED))
    assert first_piston == ("move_abs", FEED, s.part_top_mm)  # build (motor 2) up first
    assert ("move_abs", FEED, s.part_top_mm + s.settle_drop_mm) in ks  # settle drop on motor 2
    assert ("move_abs", PART, s.feed_cavity_mm) in ks  # feed cavity opened on motor 1
    assert ("move_abs", RECOATER, 250.0) in ks and ("move_abs", RECOATER, 960.0) in ks
    assert ("move_abs", RECOATER, s.level_recoat_start_mm) not in ks
    feeds = [x for x in ks if x[0] == "move_rel"]
    assert feeds and all(x[1] == PART and (x[2] or 0) < 0 for x in feeds)


def test_priming_without_plan_is_unchanged() -> None:
    s = PrimingSettings()
    assert k(compile_priming_setup(s, SafetyLimits())) == k(
        compile_priming_setup(s, SafetyLimits(), PrintSettings()))


# ---- Task 4: readers follow the roles ----------------------------------------------------------

import json  # noqa: E402
from pathlib import Path  # noqa: E402

from vention_printer_interface.control.controller import Controller  # noqa: E402
from vention_printer_interface.control.feed_budget import live_feed_available_mm  # noqa: E402
from vention_printer_interface.control.primed_state import primed_positions  # noqa: E402
from vention_printer_interface.control.print_controller import PrintController  # noqa: E402
from vention_printer_interface.recording.recorder import part_axis_for  # noqa: E402


def test_flipped_seat_zero_reads_motor_2() -> None:
    pc = PrintController(Controller(poll_interval_s=0.05), min_wait_s=0.1)
    pc._c.snapshot = lambda: {"telemetry": {"positions": {"1": 10.0, "2": 3.0}}}  # type: ignore[method-assign]
    pc.plan = flipped()
    assert pc._part_position() == 3.0
    pc.plan = PrintSettings()
    assert pc._part_position() == 10.0


def test_live_feed_reads_the_feed_axis() -> None:
    snap = {"telemetry": {"positions": {"1": 40.0, "2": 5.0},
                          "referenced": {"1": True, "2": True}}}
    assert live_feed_available_mm(snap) == (5.0, None)  # standard: motor 2
    assert live_feed_available_mm(snap, feed_axis=1) == (40.0, None)


def test_flipped_layer_accuracy_uses_motor_2(tmp_path: Path) -> None:
    # Plan location captured from a real run's metadata.json (experiment.print_settings).
    (tmp_path / "metadata.json").write_text(
        json.dumps({"experiment": {"print_settings": {"bed_layout": "flipped"}}}))
    assert part_axis_for(tmp_path) == 2
    (tmp_path / "metadata.json").write_text(
        json.dumps({"experiment": {"print_settings": {"bed_layout": "standard"}}}))
    assert part_axis_for(tmp_path) == 1
    assert part_axis_for(tmp_path / "missing") == 1  # no metadata: the historical axis


def test_primed_capture_by_role() -> None:
    assert primed_positions({"1": 30.0, "2": 2.0}, flipped()) == (2.0, 30.0)
    assert primed_positions({"1": 30.0, "2": 2.0}, PrintSettings()) == (30.0, 2.0)


# ---- review fixes (2026-12-14 whole-branch review) ---------------------------------------------

from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from vention_printer_interface.api.app import create_app  # noqa: E402
from vention_printer_interface.control.flipped_compile import (  # noqa: E402
    axis_labels,
    calibration_for_layout,
    flipped_start_blockers,
)


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05,
                     print_min_wait_s=0.1, print_step_timeout_s=5.0)
    with TestClient(app) as c:
        yield c


def test_unmeasured_flipped_plan_compiles_without_raising() -> None:
    bare = dataclasses.replace(PrintSettings(), bed_layout="flipped")
    steps = compile_print(bare)  # must not raise: the page shows "measure these positions"
    assert not [s for s in steps if s.label == "layer_start"]


def test_saving_a_flipped_plan_before_measuring_keeps_the_page_working(
        client: TestClient) -> None:
    assert client.put("/api/print-settings", json={"bed_layout": "flipped"}).status_code == 200
    r = client.get("/api/print-settings")
    assert r.status_code == 200
    assert any("flip_spread_start_mm" in x for x in r.json()["validation"])
    assert client.get("/api/print/feed-budget").status_code == 200


def test_flipped_priming_refuses_until_spread_positions_are_measured(client: TestClient) -> None:
    client.put("/api/print-settings", json={"bed_layout": "flipped"})
    r = client.post("/api/priming/run")
    assert r.status_code == 409 and "flip_spread_start_mm" in r.json()["detail"]


def test_final_capture_comes_before_the_postcoat() -> None:
    p = flipped_plan(n_print=2, capture_stages=True, capture_stages_enabled=("post_jet",),
                     postcoat_enabled=True)
    steps = compile_print(p)
    last_capture = max(i for i, s in enumerate(steps) if s.label == "capture:post_jet")
    first_post = min(i for i, s in enumerate(steps)
                     if s.phase == "postcoat" and s.label == "layer_start")
    assert last_capture < first_post  # photographed before the postcoat buries it


def test_flipped_start_refuses_standard_placement() -> None:
    # automatic placement needs the flipped bed's own placement (placement is per bed layout)
    assert flipped_start_blockers(flipped(), placement_auto=True)
    assert flipped_start_blockers(flipped(), placement_auto=True, flipped_placement=False)
    assert flipped_start_blockers(flipped(), placement_auto=True, flipped_placement=True) == []
    assert flipped_start_blockers(flipped(), placement_auto=False) == []
    assert flipped_start_blockers(PrintSettings(), placement_auto=True) == []


def test_flipped_captures_are_stored_uncalibrated_with_role_labels() -> None:
    cal = object()
    assert calibration_for_layout(flipped(), cal) is None  # fitted over the middle cylinder
    assert calibration_for_layout(PrintSettings(), cal) is cal
    assert axis_labels(flipped())[2] == "build" and axis_labels(flipped())[1] == "feed"
    assert axis_labels(PrintSettings())[1] == "build"


def test_flipped_paper_test_only_needs_the_jet_end() -> None:
    # Paper mode moves only the printhead: no spread, capture or heater positions are used.
    p = dataclasses.replace(PrintSettings(), bed_layout="flipped", paper_mode=True,
                            flip_printhead_end_mm=400.0)
    assert not [r for r in p.validate() if "flip" in r]
    bare = dataclasses.replace(p, flip_printhead_end_mm=None)
    assert any("flip_printhead_end_mm" in r for r in bare.validate())
