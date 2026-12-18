"""Waveform inspector + overclock checks + Unblocker routes, against a fake MetPrint and a test cfg.

Waveform ids/names here are made up (ZZ..): the real ones are confidential and stay out of the repo.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_unblocker import FakeHeads

from vention_printer_interface.api.app import create_app
from vention_printer_interface.meteor_remote import MeteorClient
from vention_printer_interface.meteor_remote.waveform import slot_report

CFG = """\
[System]
HeadType                 = "Xaar200X"
TickleFreqHz             = 9000
[Planes]
Plane1                   = 1:1
[Xaar200X]
Waveform11               = "{lib}"
Waveform21               = "{prt}"
[DefaultParameterValues]
WaveformFileIdx          = 21
HeadVoltage              = 21
[HeadDriver1:1]
HeadVoltage              = 21
[Head1:1]
HeadVoltageAdj           = 0.8,1.1,1.8,1.6
"""
SPECS = {"head_drop_class": 6, "waveforms": {"ZZ03": {"sclk_ns": 220, "source": "test sheet"},
                                             "ZZ01": {"sclk_ns": 200, "source": "test table"}}}


def _wf(d: Path, name: str, data: str) -> str:
    p = d / name
    p.write_text("00FF")
    p.with_suffix(".plt").write_text(f"[PaletteData]\nData = {data}\n")
    return str(p)


@pytest.fixture()
def cfg_path(tmp_path: Path) -> Path:
    d = tmp_path / "wf"
    d.mkdir()
    p = tmp_path / "Test.cfg"
    p.write_text(CFG.format(lib=_wf(d, "ZZ01-Aquinox6-2LCB-T.txt", "1,0,0,0,0,0,0,0"),
                            prt=_wf(d, "ZZ03-Aquinox6-7LCB-T.txt", "6,5,4,3,2,1,0,0")))
    return p


@pytest.fixture()
def fake() -> FakeHeads:
    return FakeHeads()


@pytest.fixture()
def api(tmp_path: Path, fake: FakeHeads, cfg_path: Path) -> Iterator[TestClient]:
    exp = tmp_path / "exp"
    exp.mkdir()
    (exp / ".waveform_specs.json").write_text(json.dumps(SPECS))
    app = create_app(backend="none", experiments_root=exp, poll_interval_s=0.05,
                     meteor_cfg=cfg_path,
                     meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port,
                                                default_timeout=3))
    with TestClient(app) as c:
        yield c


def test_slot_report_finds_the_print_waveform_and_its_limit(cfg_path: Path) -> None:
    from vention_printer_interface.meteor_remote.cfg import MeteorCfg
    from vention_printer_interface.meteor_remote.waveform import WaveformSpecs

    r = slot_report(MeteorCfg.load(cfg_path), WaveformSpecs(SPECS))
    by = {s["slot"]: s for s in r["slots"]}
    assert r["print_slots"] == [21] and by[21]["printing"] and not by[11]["printing"]
    assert r["print_max_hz"] == pytest.approx(7102.27, abs=0.01)
    assert by[11]["max_hz"] == pytest.approx(46875.0) and by[11]["levels"] == 2
    assert r["base_freq_hz"] == 9000 and "overclocked" in r["base_overclock"]


def test_inspector_route_and_entering_a_clock_period(api: TestClient) -> None:
    r = api.get("/api/meteor/waveforms").json()
    assert r["print_max_hz"] == pytest.approx(7102.27, abs=0.01)
    assert "overclocked" in r["base_overclock"]  # 9 kHz base on a 7.1 kHz waveform
    assert api.put("/api/meteor/waveform-specs",
                   json={"id": "ZZ03", "sclk_ns": 5}).status_code == 400
    ok = api.put("/api/meteor/waveform-specs", json={"id": "ZZ03", "sclk_ns": 180})
    assert ok.status_code == 200
    assert api.get("/api/meteor/waveforms").json()["print_max_hz"] == pytest.approx(8680.6,
                                                                                    abs=0.1)


def test_overclocked_clean_and_tickle_need_a_confirm(api: TestClient) -> None:
    r = api.post("/api/meteor/clean", json={"duration_s": 1, "freq_hz": 10000})
    assert r.status_code == 409 and r.json()["detail"]["overclock"] is True
    assert "skip" in r.json()["detail"]["message"]  # says why it matters, not just "no"
    r = api.post("/api/meteor/tickle-frequency", json={"hz": 9000})
    assert r.status_code == 409 and r.json()["detail"]["overclock"] is True
    assert api.post("/api/meteor/tickle-frequency",
                    json={"hz": 9000, "confirm_overclock": True}).status_code == 200
    assert api.post("/api/meteor/tickle-frequency", json={"hz": 5000}).status_code == 200


def test_overclocked_spit_needs_a_confirm(api: TestClient) -> None:
    r = api.post("/api/meteor/spit", json={"count": 100, "freq_hz": 12000})
    assert r.status_code == 409 and r.json()["detail"]["overclock"] is True
    r = api.post("/api/meteor/spit", json={"count": 100, "freq_hz": 12000,
                                           "confirm_overclock": True})
    assert r.status_code == 409 and "not spitting" in str(r.json()["detail"])  # past the check


def test_unblocker_refuses_overclock_and_needs_the_ink_confirmation(api: TestClient) -> None:
    prog = {"slot": 0, "freq_hz": 7000, "burst_s": 1.4, "rest_s": 5, "bursts": 5}
    r = api.post("/api/meteor/unblocker/start", json=prog)
    assert r.status_code == 400 and "ink" in r.json()["detail"]
    r = api.post("/api/meteor/unblocker/start",
                 json={**prog, "freq_hz": 9000, "ink_flowing": True})
    assert r.status_code == 400 and "overclocked" in r.json()["detail"]
    r = api.post("/api/meteor/unblocker/start",
                 json={**prog, "slot": 11, "freq_hz": 44000, "ink_flowing": True})
    assert r.status_code != 400  # 44 kHz is fine on the binary slot (fails later: no spittoon)
    st = api.get("/api/meteor/unblocker").json()
    assert st["temp_limit_c"] == 45.0


def test_restore_saved_voltages_route(api: TestClient, fake: FakeHeads, tmp_path: Path) -> None:
    (tmp_path / "exp" / ".unblocker_restore.json").write_text(json.dumps(
        {"HeadVoltages": {"1": {"1": "21,0.8,1.1,1.8,1.6,0,0,0"}}}))
    fake.hv["1"]["1"] = "26,0.8,1.1,1.8,1.6,0,0,0"
    assert api.get("/api/meteor/unblocker").json()["pending_restore"] is True
    r = api.post("/api/meteor/unblocker/restore")
    assert r.status_code == 200 and r.json()["pending_restore"] is False
    assert fake.hv["1"]["1"].startswith("21,")
