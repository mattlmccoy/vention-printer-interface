"""The encoder sampler, the saved calibration and the encoder routes."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from encoder_sim import simulate
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint

from vention_printer_interface.analysis.encoder_compare import NOMINAL_MM_PER_PX
from vention_printer_interface.api.app import create_app
from vention_printer_interface.control import encoder_calibration as cal
from vention_printer_interface.control.encoder_sampler import (
    BACKOFF_S,
    EncoderSampler,
    gantry_from_snapshot,
)
from vention_printer_interface.meteor_remote import MeteorClient


class Feed:
    """A scripted Meteor + controller: the encoder and gantry at a settable time."""

    def __init__(self) -> None:
        self.t_ns = 1_790_000_000_000_000_000
        self.x = 0.0
        self.freq = 0.0
        self.ready = True
        self.fail = False
        self.gan: tuple[int, float, float | None] | None = None
        self.reads = 0
        self.run_dir: Path | None = None

    def read(self) -> dict[str, Any]:
        self.reads += 1
        if self.fail:
            raise ConnectionError("Meteor closed")
        return {"scanningabsxcount": self.x, "frequency": self.freq, "pdcount": 3}

    def clock(self) -> int:
        return self.t_ns


def make(feed: Feed, calib: dict[str, Any] | None = None) -> EncoderSampler:
    return EncoderSampler(feed.read, ready=lambda: feed.ready, gantry=lambda: feed.gan,
                          run_dir=lambda: feed.run_dir, calibration=lambda: calib,
                          clock_ns=feed.clock)


def test_waits_until_meteor_is_connected() -> None:
    f = Feed()
    f.ready = False
    s = make(f)
    assert s.tick() == 0.5 and s.state == "waiting" and f.reads == 0


def test_read_failure_backs_off_then_recovers() -> None:
    f = Feed()
    s = make(f)
    f.fail = True
    assert s.tick() == BACKOFF_S and s.state == "error" and "closed" in (s.error or "")
    f.fail = False
    assert s.tick() is None and s.state == "sampling" and s.error is None


def test_run_file_changes_plus_a_heartbeat(tmp_path: Path) -> None:
    f = Feed()
    s = make(f)
    f.run_dir = tmp_path
    for i in range(200):  # 4 s at 50 Hz: moving for 1 s, then still for 3 s
        f.x = float(min(i, 50))
        f.t_ns += 20_000_000
        s.tick()
    f.run_dir = None
    s.tick()  # closes the file
    rows = list(csv.DictReader((tmp_path / "meteor" / "encoder.csv").open()))
    assert [r["x_px"] for r in rows[:3]] == ["0", "1", "2"]
    xs = [int(r["x_px"]) for r in rows]
    assert xs.count(50) in (3, 4)  # the hold costs one line a second, not fifty
    assert len(rows) <= 51 + 4
    f.run_dir = tmp_path
    f.t_ns += 20_000_000
    s.tick()
    lines = (tmp_path / "meteor" / "encoder.csv").read_text().splitlines()
    assert lines.count("host_timestamp_ns,x_px,freq_hz,pd_count") == 1  # appends, one header


def test_gantry_samples_are_taken_once_and_only_when_referenced() -> None:
    snap = {"telemetry": {"host_timestamp_ns": 5, "positions": {"3": 12.5},
                          "referenced": {"3": True}, "actual_speed": {"3": -3.0}}}
    assert gantry_from_snapshot(snap) == (5, 12.5, -3.0)
    snap["telemetry"]["referenced"] = {"3": False}  # type: ignore[index]
    assert gantry_from_snapshot(snap) is None
    assert gantry_from_snapshot({"telemetry": None}) is None
    f = Feed()
    s = make(f)
    f.gan = (5, 12.5, 0.0)
    for _ in range(3):
        f.t_ns += 20_000_000
        s.tick()
    _enc, gan = s.series()
    assert len(gan) == 1


def _play(s: EncoderSampler, f: Feed, scale_ppm: float = 0.0, lag_s: float = 0.04) -> Any:
    sim = simulate(scale_ppm=scale_ppm, lag_s=lag_s, passes=6)
    gi = 0
    for t, x, fr in zip(sim.enc.t, sim.enc.x, sim.enc.freq, strict=True):
        while gi + 1 < len(sim.gan) and sim.gan.t[gi + 1] <= t:
            gi += 1
        if sim.gan.t[gi] <= t:
            f.gan = (int(sim.gan.t[gi] * 1e9), float(sim.gan.pos[gi]), float(sim.gan.speed[gi]))
        f.t_ns, f.x, f.freq = int(t * 1e9), float(x), float(fr)
        s.tick()
    return sim


def test_live_lines_the_encoder_up_with_the_gantry() -> None:
    f = Feed()
    s = make(f)
    sim = _play(s, f, lag_s=0.04)
    live = s.live()
    fit = live["fit"]
    assert live["state"] == "sampling" and live["frame"] == "live fit"
    assert fit["lag_ms"] == pytest.approx(40, abs=8)
    assert abs(fit["drift_mm"]) < 0.3 and fit["rms_mm"] < 0.15
    assert live["encoder"]["pos_mm"] == pytest.approx(float(sim.gan.pos[-1]), abs=1.0)
    assert live["rate_hz"] == pytest.approx(50, rel=0.1)
    assert live["history"]["encoder"] and live["history"]["gantry"] and live["history"]["residual"]


def test_live_uses_the_saved_scale() -> None:
    f = Feed()
    s = make(f, {"mm_per_px": -NOMINAL_MM_PER_PX})
    _play(s, f, scale_ppm=600)
    live = s.live()
    assert live["frame"] == "calibrated"
    assert not live["fit"]["scale_fitted"]
    assert live["fit"]["rms_mm"] > 0.1  # the 600 ppm the saved scale doesn't know about


def test_live_without_motion_says_why() -> None:
    f = Feed()
    s = make(f)
    for _ in range(30):
        f.t_ns += 20_000_000
        s.tick()
    live = s.live()
    assert live["fit"] is None and "connect the controller" in live["fit_reason"]


# ------------------------------------------------------------------------------ the saved record
def _summary(**over: Any) -> dict[str, Any]:
    base = {"scale_fitted": True, "lag_fitted": True, "mm_per_px": -NOMINAL_MM_PER_PX * 1.0005,
            "lag_ms": 40.0, "rms_mm": 0.05, "span_mm": 800.0, "pairs": 300, "backlash_mm": 0.1}
    return {**base, **over}


def test_calibration_record_and_refusals(tmp_path: Path) -> None:
    rec = cal.calibration_from_summary(_summary(), source="run x")
    assert rec["scale_ppm"] == pytest.approx(500, abs=1) and rec["source"] == "run x"
    for bad in ({"scale_fitted": False}, {"lag_fitted": False},
                {"mm_per_px": NOMINAL_MM_PER_PX * 1.05}):
        with pytest.raises(cal.EncoderCalibrationError):
            cal.calibration_from_summary(_summary(**bad), source="x")
    folder = tmp_path / ".calibrations"
    assert cal.load(folder) is None
    cal.save(folder, rec)
    assert cal.load(folder) == rec
    cal.clear(folder)
    assert cal.load(folder) is None
    assert [h["action"] for h in cal.history(folder)] == ["clear", "save"]


# ------------------------------------------------------------------------------ through the API
class EncoderMetPrint(FakeMetPrint):
    def _reply(self, m: dict) -> dict:  # type: ignore[type-arg]
        r = super()._reply(m)
        if m["cmd"] == "FireFrequencyReq":
            r.update(frequency=0, pdcount=0, scanningabsxcount=-141)
        return r


@pytest.fixture()
def api(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    fake = EncoderMetPrint()
    root = tmp_path / "exp"
    app = create_app(
        backend="none", experiments_root=root, poll_interval_s=0.05,
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
    )
    with TestClient(app) as c:
        yield c, root


def _write_run(root: Path, name: str, **sim_kw: Any) -> None:
    sim = simulate(**sim_kw)
    run = root / name
    (run / "meteor").mkdir(parents=True)
    (run / "metadata.json").write_text("{}")
    with (run / "meteor" / "encoder.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["host_timestamp_ns", "x_px", "freq_hz", "pd_count"])
        for t, x, fr in zip(sim.enc.t, sim.enc.x, sim.enc.freq, strict=True):
            w.writerow([int(t * 1e9), int(x), fr, 0])
    with (run / "telemetry.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["host_timestamp_ns", "pos_3", "vspeed_3"])
        for t, p, v in zip(sim.gan.t, sim.gan.pos, sim.gan.speed, strict=True):
            w.writerow([int(t * 1e9), p, v])


def test_api_run_report_and_calibration(api: tuple[TestClient, Path]) -> None:
    c, root = api
    _write_run(root, "20261209_120000_print", scale_ppm=400, lag_s=0.05)
    r = c.get("/api/analysis/20261209_120000_print/encoder").json()
    assert r["status"] == "ok" and r["calibration"] is None
    assert r["summary"]["scale_ppm"] == pytest.approx(400, abs=25)
    assert r["passes"] and r["residual_series"] and r["encoder_series"]
    assert c.get("/api/analysis/nope/encoder").status_code == 404
    saved = c.post("/api/encoder/calibration",
                   json={"source": "run", "run": "20261209_120000_print"}).json()["calibration"]
    assert saved["scale_ppm"] == pytest.approx(400, abs=25)
    got = c.get("/api/encoder/calibration").json()
    assert got["calibration"]["source"] == "run 20261209_120000_print" and got["history"]
    assert c.get("/api/analysis/20261209_120000_print/encoder").json()["calibration"]
    assert c.delete("/api/encoder/calibration").json() == {"calibration": None}


def test_api_refuses_a_run_without_encoder_data(api: tuple[TestClient, Path]) -> None:
    c, root = api
    (root / "20261209_130000_print").mkdir(parents=True)
    (root / "20261209_130000_print" / "metadata.json").write_text("{}")
    r = c.get("/api/analysis/20261209_130000_print/encoder").json()
    assert r["status"] == "no_encoder"
    bad = c.post("/api/encoder/calibration", json={"source": "run", "run": "20261209_130000_print"})
    assert bad.status_code == 409 and "no_encoder" in bad.json()["detail"]
    short = c.post("/api/encoder/calibration", json={"source": "run"})
    assert short.status_code == 400


def test_api_live(api: tuple[TestClient, Path]) -> None:
    c, _ = api
    r = c.get("/api/meteor/encoder").json()
    assert r["state"] in ("waiting", "sampling", "stopped")  # not connected until something asks
    assert np.isfinite(r["period_s"])


# ------------------------------------------------------------------------------ position timing
def test_telemetry_stamps_when_the_position_was_read() -> None:
    import time as _time

    from vention_printer_interface.device.printer import PrinterDevice
    from vention_printer_interface.device.simulated import SimulatedTransport

    t0 = _time.time_ns()
    tel = PrinterDevice(SimulatedTransport(realtime=False), heater_io=None).read_telemetry()
    assert tel.pos_timestamp_ns is not None
    assert t0 <= tel.pos_timestamp_ns <= tel.host_timestamp_ns  # read before the poll ended


def test_gantry_rows_prefer_the_position_time() -> None:
    from vention_printer_interface.analysis.encoder_compare import gantry_from_rows

    gan = gantry_from_rows([
        {"host_timestamp_ns": "2000000000", "pos_timestamp_ns": "1900000000", "pos_3": "1"},
        {"host_timestamp_ns": "3000000000", "pos_timestamp_ns": "", "pos_3": "2"},  # old runs
    ])
    assert gan.t.tolist() == [1.9, 3.0]
    assert gantry_from_snapshot({"telemetry": {
        "host_timestamp_ns": 20, "pos_timestamp_ns": 19, "positions": {"3": 1.0},
        "referenced": {"3": True}}})[0] == 19  # type: ignore[index]
