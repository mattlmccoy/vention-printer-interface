"""Waveform library preload (Matt 2026-12-17: "preload all the waveforms we have and also preload
the right waveform for unblock"). The library is a private folder (shared settings › waveforms);
every .txt there is installed into a free Meteor cfg slot, once. Fixture ids are made up (ZZ..)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vention_printer_interface.meteor_remote.cfg import MeteorCfg
from vention_printer_interface.meteor_remote.waveform import WaveformSpecs, slot_report
from vention_printer_interface.meteor_remote.waveform_library import install_library, unblock_slot

CFG = """\
[System]
HeadType                 = "Xaar200X"
TickleFreqHz             = 9000
[Planes]
Plane1                   = 1:1
[Xaar200X]
Waveform1                = "{sample}"
Waveform21               = "{prt}"
[DefaultParameterValues]
WaveformFileIdx          = 21
HeadVoltage              = 21
[HeadDriver1:1]
HeadVoltage              = 21
"""


def _wf(d: Path, name: str, palette: str | None, body: str = "00FF") -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(body)
    if palette is not None:
        p.with_suffix(".plt").write_text(f"[PaletteData]\nData = {palette}\n")
    return p


@pytest.fixture()
def cfg_path(tmp_path: Path) -> Path:
    meteor = tmp_path / "meteor"
    sample = _wf(meteor / "wf", "Sample.txt", None, "AA")
    prt = _wf(meteor / "wf", "ZZ03-Aquinox6-7LCB-T.txt", "6,5,4,3,2,1,0,0", "PRINT")
    p = meteor / "Test.cfg"
    p.write_text(CFG.format(sample=sample, prt=prt))
    return p


@pytest.fixture()
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "shared" / "waveforms"
    _wf(lib, "ZZ03-Aquinox6-7LCB-T.txt", "6,5,4,3,2,1,0,0", "PRINT")  # the print one, already in
    _wf(lib, "ZZ01-Aquinox6-2LCB-T.txt", "1,0,0,0,0,0,0,0", "BIN")
    _wf(lib, "ZZ02-Aquinox6-3LCB-T.txt", "2,1,0,0,0,0,0,0", "THREE")
    _wf(lib, "ZZ09-Aquinox6-7LCB-T.txt", None, "NOPLT")  # no palette: levels from the name
    _wf(lib, "Copy of sample.txt", None, "AA")  # same bytes as slot 1: already installed
    return lib


def test_library_installs_new_waveforms_into_free_slots_once(cfg_path: Path, library: Path) -> None:
    r = install_library(MeteorCfg.load(cfg_path), library)
    assert sorted(r["installed"]) == ["ZZ01-Aquinox6-2LCB-T.txt", "ZZ02-Aquinox6-3LCB-T.txt",
                                      "ZZ09-Aquinox6-7LCB-T.txt"]
    assert sorted(r["skipped"]) == ["Copy of sample.txt", "ZZ03-Aquinox6-7LCB-T.txt"]
    assert r["restart_required"] is True
    c = MeteorCfg.load(cfg_path)
    slots = c.waveforms()
    assert slots[1].endswith("Sample.txt") and slots[21].endswith("ZZ03-Aquinox6-7LCB-T.txt")
    assert sorted(slots) == [1, 2, 3, 4, 21]  # the first free slots; 1 and 21 untouched
    new = Path(slots[2])
    assert new.parent == cfg_path.parent / "VPI waveforms" and new.exists()
    assert new.with_suffix(".plt").exists() or not (library / new.name).with_suffix(".plt").exists()
    again = install_library(MeteorCfg.load(cfg_path), library)
    assert again["installed"] == [] and again["restart_required"] is False


def test_missing_or_empty_library_changes_nothing(cfg_path: Path, tmp_path: Path) -> None:
    before = cfg_path.read_text()
    assert install_library(MeteorCfg.load(cfg_path), tmp_path / "nope")["installed"] == []
    assert cfg_path.read_text() == before


def test_unblock_uses_the_named_waveform_then_falls_back(cfg_path: Path, library: Path) -> None:
    install_library(MeteorCfg.load(cfg_path), library)
    specs = WaveformSpecs({"waveforms": {"ZZ01": {"sclk_ns": 200}, "ZZ02": {"sclk_ns": 200},
                                         "ZZ03": {"sclk_ns": 220}}, "unblock_waveform": "ZZ02"})
    rep = slot_report(MeteorCfg.load(cfg_path), specs)
    assert unblock_slot(rep, specs)["id"] == "ZZ02"  # named, even though it is 3-level
    specs.data["unblock_waveform"] = "ZZ77"  # not installed: first binary slot
    assert unblock_slot(rep, specs)["id"] == "ZZ01"
    specs.data.pop("unblock_waveform")
    assert unblock_slot(rep, specs)["id"] == "ZZ01"
    assert unblock_slot({"slots": []}, specs) is None


def test_waveform_without_palette_takes_levels_from_its_name(cfg_path: Path, library: Path) -> None:
    install_library(MeteorCfg.load(cfg_path), library)
    specs = WaveformSpecs({"waveforms": {"ZZ09": {"max_hz": 6000, "source": "ink guideline"}}})
    slots = slot_report(MeteorCfg.load(cfg_path), specs)["slots"]
    zz09 = next(s for s in slots if s["id"] == "ZZ09")
    assert zz09["levels"] == 7 and zz09["max_hz"] == 6000 and zz09["palette"] is None
    assert not any("enter" in w for w in zz09["warnings"])


def test_startup_installs_the_shared_library(tmp_path: Path, cfg_path: Path, library: Path) -> None:
    from fastapi.testclient import TestClient
    from test_unblocker import FakeHeads

    from vention_printer_interface.api.app import create_app
    from vention_printer_interface.meteor_remote import MeteorClient

    fake = FakeHeads()
    exp = tmp_path / "exp"
    exp.mkdir()
    app = create_app(backend="none", experiments_root=exp, poll_interval_s=0.05,
                     meteor_cfg=cfg_path,
                     shared_settings=library.parent,
                     meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port,
                                                default_timeout=3))
    with TestClient(app) as c:
        rep = c.get("/api/meteor/waveforms").json()
        assert rep["library"]["installed"] == 3 and rep["library"]["restart_required"] is True
        r = c.post("/api/meteor/waveforms/install-library").json()
        assert r["installed"] == [] and r["restart_required"] is False
    assert len(json.loads(json.dumps(MeteorCfg.load(cfg_path).waveforms()))) == 5


def test_restart_needed_only_after_vpi_added_slots_since_meteor_started() -> None:
    from vention_printer_interface.meteor_remote.waveform_library import restart_needed

    assert restart_needed(edited_at=200.0, app_started_at=100.0) is True
    assert restart_needed(edited_at=50.0, app_started_at=100.0) is False
    assert restart_needed(edited_at=None, app_started_at=100.0) is False
    assert restart_needed(edited_at=200.0, app_started_at=None) is False  # not running here


def test_setup_card_can_add_a_library_waveform_into_a_chosen_slot(tmp_path: Path, cfg_path: Path,
                                                                    library: Path) -> None:
    """Lab 2026-12-17: the Setup card's "Choose…" only listed Meteor's own folders, so "Add slot"
    never enabled. It now lists the shared library, and picking one installs it into the slot."""
    from fastapi.testclient import TestClient
    from test_unblocker import FakeHeads

    from vention_printer_interface.api.app import create_app
    from vention_printer_interface.meteor_remote import MeteorClient

    fake = FakeHeads()
    exp = tmp_path / "exp"
    exp.mkdir()
    lib_only = tmp_path / "lib-only"  # a library the start-up install hasn't touched
    app = create_app(backend="none", experiments_root=exp, poll_interval_s=0.05,
                     meteor_cfg=cfg_path, shared_settings=lib_only,
                     meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port,
                                                default_timeout=3))
    with TestClient(app) as c:
        (lib_only / "waveforms").mkdir(parents=True)  # appears after start-up's preload
        for f in library.iterdir():
            (lib_only / "waveforms" / f.name).write_bytes(f.read_bytes())
        names = c.get("/api/meteor/waveforms/library").json()["files"]
        assert "ZZ01-Aquinox6-2LCB-T.txt" in names and all(n.endswith(".txt") for n in names)
        r = c.post("/api/meteor/waveforms/install",
                   json={"library_name": "ZZ01-Aquinox6-2LCB-T.txt", "slot": 29})
        assert r.status_code == 200, r.text
        assert r.json()["slot"] == 29 and r.json()["restart_required"] is True
        assert MeteorCfg.load(cfg_path).waveforms()[29].endswith("ZZ01-Aquinox6-2LCB-T.txt")
        busy = c.post("/api/meteor/waveforms/install",
                      json={"library_name": "ZZ02-Aquinox6-3LCB-T.txt", "slot": 21})
        assert busy.status_code == 409 and "21" in busy.json()["detail"]  # never the print slot
        bad = c.post("/api/meteor/waveforms/install", json={"library_name": "../x.txt"})
        assert bad.status_code == 400
