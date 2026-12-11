"""Meteor control page: the narrow cfg editor (waveforms, base voltage, tickle frequency) and the
manual-control / live-calibration routes, against a fake MetPrint."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint

from vention_printer_interface.api.app import create_app
from vention_printer_interface.meteor_remote import MeteorClient, Sig
from vention_printer_interface.meteor_remote.cfg import CfgEditError, MeteorCfg, plan_edit

CFG = """\
[System]
PccType                  = "PCC2E"
HeadType                 = "Xaar200X"
Scanning                 = 1                            ; Set to 1 if scanning printer
TickleFreqHz             = 9000
[Planes]
Plane1                   = 1:1
[Xaar200X]
Xdpi                     = 720                          ; Target X resolution
Waveform1                = "{wf1}"; default working waveform file
Waveform21               = "{wf21}"
[DefaultParameterValues]
WaveformFileIdx          = 1                            ; Global default value
HeadVoltage              = 21                           ; Vi default value
[HeadDriver1:1]
HeadVoltage              = 26
WaveformFileIdx          = 21
[HeadDriver1:2]
HeadVoltage              = 14

[Head1:1]
HeadVoltageAdj           = 0.813,1.063,1.75,1.563
"""


@pytest.fixture()
def cfg_path(tmp_path: Path) -> Path:
    wfs = {}
    for name in ("wf1", "wf21", "wf30"):
        f = tmp_path / "wf" / f"{name}.txt"
        f.parent.mkdir(exist_ok=True)
        f.write_text("waveform")
        wfs[name] = str(f)
    p = tmp_path / "Test.cfg"
    p.write_text(CFG.format(**wfs), encoding="utf-8")
    return p


def test_cfg_summary(cfg_path: Path) -> None:
    s = MeteorCfg.load(cfg_path).summary()
    assert s["head_type"] == "Xaar200X" and s["tickle_freq_hz"] == 9000
    assert [w["idx"] for w in s["waveforms"]] == [1, 21]
    assert all(w["exists"] for w in s["waveforms"])
    hd = {(d["pcc"], d["hdc"]): d for d in s["head_drivers"]}
    assert hd[(1, 1)]["waveform_idx"] == 21 and hd[(1, 1)]["used"] is True
    assert hd[(1, 2)]["waveform_idx"] == 1 and not hd[(1, 2)]["waveform_explicit"]
    assert s["voltage_range"] == [15.0, 30.0]


def test_cfg_edit_is_narrow_and_backed_up(cfg_path: Path) -> None:
    before = cfg_path.read_text()
    c = MeteorCfg.load(cfg_path)
    wf30 = str(cfg_path.parent / "wf" / "wf30.txt")
    changes = plan_edit(c, {
        "waveform_slots": {"30": wf30},
        "head_drivers": [{"pcc": 1, "hdc": 1, "waveform_idx": 30, "head_voltage": 24.5},
                         {"pcc": 1, "hdc": 2, "waveform_idx": 21}],
        "tickle_freq_hz": 8000,
    })
    backup = c.edit(changes)
    assert backup.read_text() == before
    after = cfg_path.read_text()
    # comments + alignment of touched lines kept; untouched lines byte-identical
    assert "Scanning                 = 1                            ; Set to 1" in after
    assert "TickleFreqHz             = 8000" in after
    assert f'Waveform30               = "{wf30}"' in after
    assert "[Head1:1]\nHeadVoltageAdj           = 0.813,1.063,1.75,1.563" in after
    hd = {(d["pcc"], d["hdc"]): d for d in MeteorCfg.load(cfg_path).head_drivers()}
    assert hd[(1, 1)]["waveform_idx"] == 30 and hd[(1, 1)]["head_voltage"] == 24.5
    assert hd[(1, 2)]["waveform_idx"] == 21  # key inserted into a section that lacked it
    assert sum(1 for line in after.splitlines() if line.startswith("[HeadDriver1:2]")) == 1


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ({"head_drivers": [{"pcc": 1, "hdc": 1, "waveform_idx": 7}]}, "not defined"),
        ({"head_drivers": [{"pcc": 1, "hdc": 1, "head_voltage": 40}]}, "outside"),
        ({"head_drivers": [{"pcc": 2, "hdc": 1, "head_voltage": 20}]}, "no [HeadDriver2:1]"),
        ({"waveform_slots": {"5": "C:/nope/missing.txt"}}, "not found"),
        ({"tickle_freq_hz": 10}, "82..100000"),
        ({}, "nothing to change"),
    ],
)
def test_cfg_edit_rejects(cfg_path: Path, body: dict, msg: str) -> None:
    with pytest.raises(CfgEditError, match=msg.replace("[", r"\[")):
        plan_edit(MeteorCfg.load(cfg_path), body)


@pytest.fixture()
def fake() -> FakeMetPrint:
    return FakeMetPrint()


@pytest.fixture()
def api(tmp_path: Path, fake: FakeMetPrint, cfg_path: Path) -> Iterator[TestClient]:
    app = create_app(
        backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
        meteor_cfg=cfg_path,
    )
    with TestClient(app) as c:
        yield c


def sent(fake: FakeMetPrint, cmd: str) -> list[dict]:
    return [m for m in fake.received if m["cmd"] == cmd]


def test_overview_and_manual_controls(api: TestClient, fake: FakeMetPrint) -> None:
    ov = api.get("/api/meteor/overview").json()
    assert ov["telemetry"]["enabled"] and ov["api"]["result"] == "Success"
    assert api.post("/api/meteor/tickle", json={"enabled": True, "hdc": 1}).status_code == 200
    assert api.post("/api/meteor/tickle-frequency", json={"hz": 7000}).status_code == 200
    assert api.post("/api/meteor/force-pd").status_code == 200
    assert api.post("/api/meteor/head-power", json={"on": False}).status_code == 200
    sigs = [(m["signalid"] & 0xFF, m["signalstate"]) for m in sent(fake, "SetSignalReq")]
    assert sigs == [(Sig.ENABLETICKLE, 1), (Sig.SET_TICKLE_FREQ, 7000), (Sig.FORCEPD, 0),
                    (Sig.HDPOWER, 0)]
    assert api.post("/api/meteor/queue", json={"operate": "explode"}).status_code == 400
    assert api.post("/api/meteor/queue", json={"operate": "delete"}).status_code == 400
    assert api.post("/api/meteor/queue", json={"operate": "stop"}).status_code == 200
    assert api.post("/api/meteor/print-mode", json={"name": "NEW"}).status_code == 200


def test_live_calibration(api: TestClient, fake: FakeMetPrint) -> None:
    bad = api.put("/api/meteor/calibration", json={"sections": {"Waveform": 1}})
    assert bad.status_code == 400
    hv = {"1": {"1": "26.0,0.9,1.1,1.8,1.6,0,0,0"}}
    r = api.put("/api/meteor/calibration", json={"sections": {"HeadVoltages": hv}})
    assert r.status_code == 200, r.json()
    assert sent(fake, "UpdateCalibrationReq")[-1]["HeadVoltages"] == hv


def test_config_edit_route(api: TestClient, cfg_path: Path) -> None:
    g = api.get("/api/meteor/config").json()
    assert g["editable"] and g["head_type"] == "Xaar200X"
    files = api.get("/api/meteor/waveform-files").json()["files"]
    assert any(f.endswith("wf30.txt") for f in files)
    r = api.put("/api/meteor/config",
                json={"head_drivers": [{"pcc": 1, "hdc": 1, "waveform_idx": 1}]})
    assert r.status_code == 200 and r.json()["restart_required"] is True
    assert Path(r.json()["backup"]).is_file()
    assert "WaveformFileIdx          = 1" in cfg_path.read_text().split("[HeadDriver1:1]")[1]
    bad = api.put("/api/meteor/config",
                  json={"head_drivers": [{"pcc": 1, "hdc": 1, "head_voltage": 99}]})
    assert bad.status_code == 400 and "outside" in bad.json()["detail"]
    assert api.post("/api/meteor/restart", json={}).status_code == 409  # must confirm


def test_routes_need_meteor_configured(tmp_path: Path) -> None:
    app = create_app(backend="none", experiments_root=tmp_path)
    with TestClient(app) as c:
        assert c.get("/api/meteor/telemetry").json() == {"enabled": False}
        r = c.post("/api/meteor/tickle", json={"enabled": True})
        assert r.status_code == 409 and "--meteor-host" in r.json()["detail"]


def test_cfg_run_snapshot_records_waveform_palette_and_voltages(cfg_path: Path) -> None:
    """What a run records about the heads: only printing head drivers ([Planes]), each with its
    waveform, that waveform's palette (the .plt beside it) and the head + channel voltages."""
    wf21 = cfg_path.parent / "wf" / "wf21.plt"
    wf21.write_text("[PaletteData]\nHeadType = Xaar200X\n;Data = 0,1,2,3,4,5,6,7\n"
                    "Data = 6,5,4,3,2,1,0,0   ; GL0..GL7\n")
    snap = MeteorCfg.load(cfg_path).run_snapshot()
    assert snap["head_type"] == "Xaar200X" and snap["tickle_freq_hz"] == 9000
    assert snap["cfg_path"] == str(cfg_path) and snap["cfg_saved_at"]
    (hd,) = snap["head_drivers"]  # HDC 1:2 isn't in a plane
    assert (hd["pcc"], hd["hdc"], hd["waveform_idx"], hd["waveform"]) == (1, 1, 21, "wf21.txt")
    assert hd["waveform_found"] is True and hd["palette"] == [6, 5, 4, 3, 2, 1, 0, 0]
    assert hd["head_voltage"] == 26 and hd["voltage_adj"] == [0.813, 1.063, 1.75, 1.563]
    assert hd["channel_voltages"] == [26.813, 27.063, 27.75, 27.563]
    wf21.unlink()
    assert MeteorCfg.load(cfg_path).run_snapshot()["head_drivers"][0]["palette"] is None


# The lab head's real offsets and trims (Test-Xaar-2002.cfg, HDC 1:1): row 1 runs +2.125 V offset
# and +0.25 V on ASIC 0, so Vi may be at most 29 - 2.375 = 26.625 V (shown as 26.6 V).
LAB_TRIMS = """\
HeadVoltageAdj           = 2.125,2,1.625,1.375
VoltageTrim0             = 0.25,-0.188,0.063,-0.125
VoltageTrim7             = -0.313,0.25,-0.063,0.125
"""


def _lab_head(cfg_path: Path, vi: float) -> Path:
    text = cfg_path.read_text().replace(
        "HeadVoltageAdj           = 0.813,1.063,1.75,1.563\n", LAB_TRIMS)
    text = text.replace("[HeadDriver1:1]\nHeadVoltage              = 26",
                        f"[HeadDriver1:1]\nHeadVoltage              = {vi:g}")
    cfg_path.write_text(text, encoding="utf-8")
    return cfg_path


def test_drive_limit_counts_row_offset_and_asic_trim(cfg_path: Path) -> None:
    c = MeteorCfg.load(_lab_head(cfg_path, 26))
    rows = c.row_offsets(1, 1)
    assert [(r["row"], r["voffset"], r["ptrim"]) for r in rows] == [
        (1, 2.125, 0.25), (2, 2.0, 0.25), (3, 1.625, 0.063), (4, 1.375, 0.125)]
    d = c.drive_check(1, 1, 26)
    assert d["max_vdd2"] == 28.375 and d["row"] == 1 and d["limit_v"] == 29.0
    assert d["max_head_voltage"] == 26.6 and d["over"] is False
    assert c.summary()["drive_warnings"] == [] and c.summary()["drive_limit_v"] == 29.0
    assert plan_edit(c, {"head_drivers": [{"pcc": 1, "hdc": 1, "head_voltage": 26.6}]})
    with pytest.raises(CfgEditError, match=r"29\.38 V .*29 V limit per ASIC\. Use 26\.6 V or less"):
        plan_edit(c, {"head_drivers": [{"pcc": 1, "hdc": 1, "head_voltage": 27}]})
    # A head driver with no offsets or trims may go up to the limit itself.
    assert MeteorCfg.load(cfg_path).drive_check(1, 2, 14)["max_head_voltage"] == 29.0


def test_over_limit_cfg_is_flagged_in_summary_and_run_record(cfg_path: Path) -> None:
    c = MeteorCfg.load(_lab_head(cfg_path, 27))
    (w,) = c.summary()["drive_warnings"]
    assert w.startswith("HDC 1:1 at 27 V drives row 1 at 29.38 V (row 1 offset +2.125 V + ASIC "
                        "trim +0.25 V)")
    snap = c.run_snapshot()
    assert snap["drive_warnings"] == [w]
    assert snap["head_drivers"][0]["max_drive_v"] == 29.375
    assert snap["head_drivers"][0]["drive_limit_v"] == 29.0


def test_status_and_live_voltages_respect_the_drive_limit(
        tmp_path: Path, fake: FakeMetPrint, cfg_path: Path) -> None:
    _lab_head(cfg_path, 27)
    app = create_app(
        backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
        meteor_cfg=cfg_path,
    )
    with TestClient(app) as c:
        (w,) = c.get("/api/meteor/status").json()["drive_warnings"]
        assert "29.38 V" in w
        hi = {"1": {"1": "27.0,2.125,2,1.625,1.375,0,0,0"}}
        r = c.put("/api/meteor/calibration", json={"sections": {"HeadVoltages": hi}})
        assert r.status_code == 400 and "26.6 V or less" in r.json()["detail"]
        assert not sent(fake, "UpdateCalibrationReq")
        # Lower offsets in the same live edit make 27 V fine: 27 + 1.5 + 0.25 = 28.75 V.
        ok = {"1": {"1": "27.0,1.5,1.5,1.5,1.375,0,0,0"}}
        r = c.put("/api/meteor/calibration", json={"sections": {"HeadVoltages": ok}})
        assert r.status_code == 200, r.json()
