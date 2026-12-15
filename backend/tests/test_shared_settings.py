"""Shared settings sync (spec docs/superpowers/specs/2026-12-15-shared-settings-design.md).

Two temp experiments roots stand in for two computers ("mac", "pc"); a third folder is the shared
Dropbox folder. File names are the operator's real dotfiles (probed 2026-12-14).
"""

import json
import os
import time
from pathlib import Path

from vention_printer_interface.control.shared_settings import SharedSync


def _w(p: Path, data: object) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))


def _r(p: Path) -> object:
    return json.loads(p.read_text())


def setup(tmp_path: Path) -> tuple[Path, Path, Path]:
    mac, pc, shared = tmp_path / "mac", tmp_path / "pc", tmp_path / "shared"
    for d in (mac, pc, shared):
        d.mkdir()
    return mac, pc, shared


def test_first_machine_seeds_an_empty_shared_folder(tmp_path: Path) -> None:
    mac, _, shared = setup(tmp_path)
    _w(mac / ".print_settings.json", {"settle_s": 1.0})
    _w(mac / ".limits.json", {"max_speed": {"4": 300}})
    _w(mac / ".calibrations" / "backlash_a1_x.json", {"a": 1})
    rep = SharedSync(mac, shared, "mac").sync(busy=False)
    assert {"print_settings", "limits", "calibrations"} <= set(rep.pushed)
    assert _r(shared / ".print_settings.json") == {"settle_s": 1.0}
    assert _r(shared / ".calibrations" / "backlash_a1_x.json") == {"a": 1}
    assert _r(shared / "manifest.json")["print_settings"]["machine"] == "mac"


def test_a_machine_joining_takes_the_shared_copy(tmp_path: Path) -> None:
    mac, pc, shared = setup(tmp_path)
    _w(mac / ".print_settings.json", {"settle_s": 1.0})
    SharedSync(mac, shared, "mac").sync(busy=False)
    _w(pc / ".print_settings.json", {"settle_s": 0.05})  # the PC's old, never-synced copy
    rep = SharedSync(pc, shared, "pc").sync(busy=False)
    assert rep.pulled == ["print_settings"]
    assert _r(pc / ".print_settings.json") == {"settle_s": 1.0}


def test_an_edit_travels_to_the_other_machine(tmp_path: Path) -> None:
    mac, pc, shared = setup(tmp_path)
    _w(mac / ".priming.json", {"thick_feed_mm": 7})
    a, b = SharedSync(mac, shared, "mac"), SharedSync(pc, shared, "pc")
    a.sync(busy=False)
    b.sync(busy=False)
    _w(mac / ".priming.json", {"thick_feed_mm": 9})
    assert a.sync(busy=False).pushed == ["priming"]
    assert b.sync(busy=False).pulled == ["priming"]
    assert _r(pc / ".priming.json") == {"thick_feed_mm": 9}


def test_a_pull_waits_while_printing(tmp_path: Path) -> None:
    mac, pc, shared = setup(tmp_path)
    _w(mac / ".limits.json", {"v": 1})
    a, b = SharedSync(mac, shared, "mac"), SharedSync(pc, shared, "pc")
    a.sync(busy=False)
    b.sync(busy=False)
    _w(mac / ".limits.json", {"v": 2})
    a.sync(busy=False)
    rep = b.sync(busy=True)
    assert rep.deferred == ["limits"] and rep.pulled == []
    assert _r(pc / ".limits.json") == {"v": 1}
    assert b.sync(busy=False).pulled == ["limits"]


def test_both_edited_newer_wins_and_the_loser_is_kept(tmp_path: Path) -> None:
    mac, pc, shared = setup(tmp_path)
    _w(mac / ".print_settings.json", {"v": 0})
    a, b = SharedSync(mac, shared, "mac"), SharedSync(pc, shared, "pc")
    a.sync(busy=False)
    b.sync(busy=False)
    _w(pc / ".print_settings.json", {"v": "pc"})
    old = time.time() - 60
    os.utime(pc / ".print_settings.json", (old, old))
    _w(mac / ".print_settings.json", {"v": "mac"})
    a.sync(busy=False)  # mac pushes its newer edit
    rep = b.sync(busy=False)  # pc also changed: mac's is newer, pc's is kept as a conflict
    assert rep.conflicts == ["print_settings"]
    assert _r(pc / ".print_settings.json") == {"v": "mac"}
    kept = list(shared.glob(".print_settings.json.conflict-pc-*"))
    assert kept and _r(kept[0]) == {"v": "pc"}


def test_a_half_synced_file_is_not_pulled(tmp_path: Path) -> None:
    mac, pc, shared = setup(tmp_path)
    _w(pc / ".limits.json", {"v": 1})
    b = SharedSync(pc, shared, "pc")
    b.sync(busy=False)
    (shared / ".limits.json").write_text('{"v": 2')  # Dropbox mid-transfer
    rep = b.sync(busy=False)
    assert rep.pulled == [] and _r(pc / ".limits.json") == {"v": 1}


def test_syncing_twice_is_a_no_op(tmp_path: Path) -> None:
    mac, _, shared = setup(tmp_path)
    _w(mac / ".priming.json", {"x": 1})
    a = SharedSync(mac, shared, "mac")
    a.sync(busy=False)
    rep = a.sync(busy=False)
    assert rep.pushed == rep.pulled == rep.conflicts == rep.deferred == []


def test_per_machine_files_are_never_shared(tmp_path: Path) -> None:
    mac, _, shared = setup(tmp_path)
    for f in (".vision_roles.json", ".vision_science_uid.json", ".reference.json", ".primed.json",
              ".remote_access.json", ".meteor_safety.json"):
        _w(mac / f, {"local": True})
    SharedSync(mac, shared, "mac").sync(busy=False)
    assert not [p for p in shared.rglob("*") if p.is_file() and p.name != "manifest.json"]


def test_calibration_folders_are_shared(tmp_path: Path) -> None:
    mac, pc, shared = setup(tmp_path)
    _w(mac / "vision_calibrations" / "cal-20261027T175542Z" / "calibration.json", {"k": 1})
    (mac / "vision_calibrations" / "cal-20261027T175542Z" / "raw.jpg").write_bytes(b"\xff\xd8")
    _w(mac / ".vision_calibration.json", {"active": "cal-20261027T175542Z"})
    SharedSync(mac, shared, "mac").sync(busy=False)
    SharedSync(pc, shared, "pc").sync(busy=False)
    raw = pc / "vision_calibrations" / "cal-20261027T175542Z" / "raw.jpg"
    assert raw.read_bytes() == b"\xff\xd8"
    assert _r(pc / ".vision_calibration.json") == {"active": "cal-20261027T175542Z"}


def test_status_reports_each_item(tmp_path: Path) -> None:
    mac, _, shared = setup(tmp_path)
    _w(mac / ".limits.json", {"v": 1})
    a = SharedSync(mac, shared, "mac")
    a.sync(busy=False)
    st = a.status()
    assert st["limits"]["state"] == "in sync" and st["limits"]["machine"] == "mac"
    assert st["camera_settings"]["state"] == "not set yet"


def test_placement_geometry_is_shared_but_a_pending_ruler_is_not(tmp_path: Path) -> None:
    # File names from the ruler-calibration PR (#203): per-layout geometry is shared;
    # ruler_pending.json is this computer's in-progress calibration state.
    mac, _, shared = setup(tmp_path)
    _w(mac / ".calibrations" / "bed_geometry.json", {"pd_to_edge_mm": 12.0})
    _w(mac / ".calibrations" / "bed_geometry_flipped.json", {"pd_to_edge_mm": 30.0})
    _w(mac / ".calibrations" / "ruler_pending.json", {"job": "ruler"})
    SharedSync(mac, shared, "mac").sync(busy=False)
    assert (shared / ".calibrations" / "bed_geometry_flipped.json").exists()
    assert not (shared / ".calibrations" / "ruler_pending.json").exists()
