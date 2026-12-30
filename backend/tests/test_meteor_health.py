"""Head health (temperatures, errors, pause rules, head-power watchdog) and live swaths."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint
from test_meteor_wiring import Head

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.meteor_health import HealthSettings, MeteorHealth
from vention_printer_interface.control.meteor_service import MeteorService, normalize_swath
from vention_printer_interface.control.print_settings import PrintSettings
from vention_printer_interface.meteor_remote import MeteorClient, MeteorError, Sig
from vention_printer_interface.meteor_remote.client import (
    ErrorRecord,
    JobEventRecord,
    count_error,
)

BENIGN = "HDC1: Invalid row in GetVDefault"  # a GetCalibrationReq side effect


class FakeClient:
    host = "127.0.0.1"

    def __init__(self) -> None:
        self.error_log: dict[str, ErrorRecord] = {}
        self.temps: dict[tuple[int, int, int], float] = {(1, 1, 1): 21.5}
        self.watchdog: list[int] = []
        self.temp_reads = 0

    def head_temperature(self, pcc: int = 1, hdc: int = 1, head: int = 1) -> float:
        self.temp_reads += 1
        if (pcc, hdc, head) not in self.temps:
            raise MeteorError("HeadTemperatureReq", "HeadIdNotExist")
        return self.temps[(pcc, hdc, head)]

    def hdc_serial(self, pcc: int = 1, hdc: int = 1) -> dict[str, Any]:
        return {"result": "Success", "headsupported": False, "serialnumber": ""}

    def power_watchdog(self, seconds: int) -> dict[str, Any]:
        self.watchdog.append(seconds)
        return {"result": "Success"}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def make(tmp_path: Path, running: bool = False) -> tuple[MeteorHealth, FakeClient, Clock, list]:
    client, clock, pauses = FakeClient(), Clock(), []
    h = MeteorHealth(client, connect_fn=lambda: None, print_running_fn=lambda: running,
                     pause_fn=pauses.append, settings_path=tmp_path / ".meteor_health.json",
                     clock=clock)
    return h, client, clock, pauses


def test_discovers_heads_once_and_records_temperatures(tmp_path: Path) -> None:
    h, client, clock, _ = make(tmp_path)
    h.tick()
    snap = h.snapshot()
    assert [x["key"] for x in snap["heads"]] == ["1:1:1"]
    assert snap["heads"][0]["temp_c"] == 21.5
    assert snap["heads"][0]["serial"] is None and snap["heads"][0]["supported"] is False
    assert snap["reachable"] is True and len(snap["history"]) == 1
    reads = client.temp_reads
    clock.t += 1.0
    h.tick()  # within the 5 s period: no new read, no rediscovery
    assert client.temp_reads == reads
    client.temps[(1, 1, 1)] = 22.0
    clock.t += 5.0
    h.tick()
    assert client.temp_reads == reads + 1  # only the known head is read now
    assert [p["temps"]["1:1:1"] for p in h.snapshot()["history"]] == [21.5, 22.0]


def test_temperature_rule_pauses_only_a_running_print_once_per_excursion(tmp_path: Path) -> None:
    h, client, clock, pauses = make(tmp_path, running=True)
    h.set_rules(False, 40.0)
    client.temps[(1, 1, 1)] = 41.0
    h.tick()
    assert len(pauses) == 1 and "too hot" in pauses[0]
    clock.t += 5
    h.tick()
    assert len(pauses) == 1  # still hot: not re-reported
    client.temps[(1, 1, 1)] = 39.0
    clock.t += 5
    h.tick()
    client.temps[(1, 1, 1)] = 42.0
    clock.t += 5
    h.tick()
    assert len(pauses) == 2  # cooled, then hot again
    assert h.snapshot()["events"][0]["action"] == "paused the print"

    idle, c2, _, p2 = make(tmp_path / "idle", running=False)
    idle.set_rules(False, 40.0)
    c2.temps[(1, 1, 1)] = 45.0
    idle.tick()
    assert p2 == [] and idle.snapshot()["events"][0]["action"] == "logged (no print running)"


def test_errors_benign_and_old_are_ignored_and_rule_pauses(tmp_path: Path) -> None:
    h, client, clock, pauses = make(tmp_path, running=True)
    count_error(client.error_log, clock.t - 50, "from before the operator started")
    h.tick()
    assert h.snapshot()["events"] == []
    count_error(client.error_log, clock.t + 1, BENIGN)
    count_error(client.error_log, clock.t + 2, "PCC1 lost encoder")
    clock.t += 3
    h.tick()
    ev = h.snapshot()["events"]
    assert [e["text"] for e in ev] == ["PCC1 lost encoder"] and ev[0]["action"] == "logged only"
    assert pauses == []
    h.set_rules(True, None)
    count_error(client.error_log, clock.t + 1, "HDC1 head fault")
    clock.t += 2
    h.tick()
    assert pauses == ["Meteor error: HDC1 head fault"]
    assert h.snapshot()["events"][0]["paused"] is True


TIFF = "[077b4] 22-12-2026 11:39:54.{ms:03d} *** CTiffLoader::Open() Failed to open file"


def test_a_repeated_error_is_one_event_with_a_count_and_last_seen(tmp_path: Path) -> None:
    h, client, clock, _ = make(tmp_path, running=True)
    sent: list[dict[str, Any]] = []
    h._event_fn = lambda kind, data: sent.append({"kind": kind, **(data or {})})
    first = clock.t + 1
    for ms in range(300):  # more than the client's 200-line buffer, in one tick
        count_error(client.error_log, first, TIFF.format(ms=ms))
    count_error(client.error_log, first, "PCC1 lost encoder")
    clock.t += 2
    h.tick()
    last = clock.t + 1
    count_error(client.error_log, last, TIFF.format(ms=999))
    clock.t += 2
    h.tick()
    h.tick()  # nothing new: nothing reported
    ev = {e["text"].split("] ")[-1][-25:]: e for e in h.snapshot()["events"]}
    assert len(h.snapshot()["events"]) == 2
    tiff = ev[TIFF.format(ms=999)[-25:]]
    assert (tiff["count"], tiff["first_t"], tiff["t"]) == (301, first, last)
    assert ev["PCC1 lost encoder"]["count"] == 1
    assert [(e["kind"], e["count"]) for e in sent] == [
        ("meteor_health_error", 300), ("meteor_health_error", 1), ("meteor_health_error", 1)]


def test_every_new_occurrence_of_a_repeated_error_still_applies_the_pause_rule(
    tmp_path: Path,
) -> None:
    h, client, clock, pauses = make(tmp_path, running=True)
    h.set_rules(True, None)
    for n in (1, 2, 3):  # e.g. resumed after each pause, and the error comes back
        count_error(client.error_log, clock.t + 1, TIFF.format(ms=n))
        clock.t += 2
        h.tick()
        h.tick()
        assert len(pauses) == n
    ev = h.snapshot()["events"]
    assert len(ev) == 1 and ev[0]["paused"] is True and ev[0]["count"] == 3


def test_watchdog_renews_disarms_and_persists(tmp_path: Path) -> None:
    h, client, clock, _ = make(tmp_path)
    h.set_watchdog(True, 20)
    assert client.watchdog == [20] and h.snapshot()["watchdog"]["armed"]
    clock.t += 4
    h.tick()
    assert client.watchdog == [20]  # renews every timeout/4 = 5 s
    clock.t += 1.5
    h.tick()
    assert client.watchdog == [20, 20]
    assert HealthSettings.load(tmp_path / ".meteor_health.json").watchdog_enabled is True

    # a restarted operator re-arms from the saved setting on its first tick
    h2, c2, _, _ = make(tmp_path)
    h2.tick()
    assert c2.watchdog == [20]
    h2.stop()  # graceful stop disarms so the restart doesn't cut head power
    assert c2.watchdog == [20, 0]

    h.set_watchdog(False, 20)
    assert client.watchdog[-1] == 0 and not h.snapshot()["watchdog"]["armed"]
    assert HealthSettings.load(tmp_path / ".meteor_health.json").watchdog_enabled is False
    with pytest.raises(ValueError, match="1..65"):
        h.set_watchdog(True, 99)


def test_unreachable_meteor_backs_off(tmp_path: Path) -> None:
    calls: list[int] = []

    def refuse() -> None:
        calls.append(1)
        raise ConnectionRefusedError("no MetIndustrial")

    clock = Clock()
    h = MeteorHealth(FakeClient(), connect_fn=refuse, print_running_fn=lambda: False,
                     pause_fn=lambda r: None, clock=clock)
    h.tick()
    h.tick()
    assert len(calls) == 1 and h.snapshot()["reachable"] is False
    clock.t += 11
    h.tick()
    assert len(calls) == 2


def test_normalize_swath_ignores_case_and_strings() -> None:
    s = normalize_swath(0, {"IsReverse": "True", "SwathLengthPx": "11520", "SwathLoaded": True,
                            "SwathPrinted": False, "SwathStartPx": 0, "YPrintPosition": 512})
    assert s == {"index": 1, "reverse": True, "y_px": 512.0, "start_px": 0.0,
                 "length_px": 11520.0, "loaded": True, "printed": False, "state": "loaded"}
    assert normalize_swath(4, {"swathprinted": "true"})["state"] == "printed"
    assert normalize_swath(4, {})["state"] == "waiting"


def test_live_swaths_reads_job_swaths_encoder_and_events() -> None:
    client = MeteorClient("127.0.0.1", 1, 2)
    svc = MeteorService(client, snapshot_fn=Head().snapshot, plan_fn=PrintSettings,
                        job_fn=lambda: None)
    svc._connected = True
    client.current_job_state = lambda: {  # type: ignore[method-assign]
        "result": "Success", "jobId": "L142", "jobState": "Printing", "fileName": "a.tif"}
    client.swath_details = lambda jobid: {  # type: ignore[method-assign]
        "result": "Success", "swathsRequired": "2",
        "swaths": [{"SwathPrinted": True}, {"SwathLoaded": True, "IsReverse": True}]}
    client.encoder = lambda: {  # type: ignore[method-assign]
        "frequency": 8940, "pdcount": 3, "scanningabsxcount": 11520}
    client.job_events["L141"].append(JobEventRecord("L141", "JobSetComplete", 1.0))
    client.job_events["L142"].append(JobEventRecord("L142", "JobSetStarted", 2.0))
    out = svc.live_swaths()
    assert out["jobid"] == "L142" and out["swaths_required"] == 2
    assert [s["state"] for s in out["swaths"]] == ["printed", "loaded"]
    assert out["encoder"] == {"frequency_hz": 8940.0, "pd_count": 3.0, "scan_x_px": 11520.0}
    assert [e["jobid"] for e in out["events"]] == ["L142", "L141"]

    client.current_job_state = lambda: {  # type: ignore[method-assign]
        "result": "JobIdNotFound", "jobId": "", "jobState": "JobNotExist"}
    idle = svc.live_swaths()
    assert idle["jobid"] is None and idle["swaths"] == []


# ---------------------------------------------------------------- routes, against a fake MetPrint
@pytest.fixture()
def api(tmp_path: Path) -> Iterator[tuple[TestClient, FakeMetPrint]]:
    fake = FakeMetPrint()
    app = create_app(
        backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
        meteor_cfg=tmp_path / "missing.cfg",
    )
    with TestClient(app) as c:
        yield c, fake


def _wdt(fake: FakeMetPrint) -> list[int]:
    return [m["signalstate"] for m in fake.received
            if m["cmd"] == "SetSignalReq" and m["signalid"] & 0xFF == Sig.HDPWR_SET_WDT]


def test_health_routes(api: tuple[TestClient, FakeMetPrint]) -> None:
    c, fake = api
    deadline = time.monotonic() + 5
    snap = c.get("/api/meteor/health").json()
    while not snap["history"] and time.monotonic() < deadline:
        time.sleep(0.1)
        snap = c.get("/api/meteor/health").json()
    assert snap["heads"] and snap["heads"][0]["temp_c"] == 40.2
    assert c.put("/api/meteor/health/rules",
                 json={"pause_on_error": True, "temp_limit_c": 45}).json()["rules"] == {
        "pause_on_error": True, "temp_limit_c": 45.0}
    assert c.put("/api/meteor/health/rules", json={"temp_limit_c": 200}).status_code == 422
    assert c.put("/api/meteor/watchdog", json={"enabled": True, "timeout_s": 30}).json()[
        "watchdog"]["armed"] is True
    assert c.put("/api/meteor/watchdog", json={"enabled": False}).json()["watchdog"]["armed"] \
        is False
    assert _wdt(fake)[0] == 30 and _wdt(fake)[-1] == 0
    sw = c.get("/api/meteor/swaths").json()
    assert sw["swaths"] == [] and "encoder" in sw


def test_swath_details_refused_once_per_job_is_not_asked_again() -> None:
    # 2026-12-10, lab: MetIndustrial refuses swath details for a non-scanning job ("can only be
    # called on a queued scanning job") and logs it EVERY time — per confirmed page and per Live
    # tab poll. Ask once per job; reuse the refusal after that.
    calls: list[str] = []

    def swaths(jobid: str) -> dict:
        calls.append(jobid)
        return {"result": "CommandUnavailable", "swaths": []}

    client = MeteorClient("127.0.0.1", 1, 2)
    svc = MeteorService(client, snapshot_fn=Head().snapshot, plan_fn=PrintSettings,
                        job_fn=lambda: None)
    svc._connected = True
    client.swath_details = swaths  # type: ignore[method-assign]
    client.current_job_state = lambda: {  # type: ignore[method-assign]
        "result": "Success", "jobId": "J1", "jobState": "Printing"}
    client.encoder = lambda: {}  # type: ignore[method-assign]
    got: list[tuple[int, dict]] = []
    svc.swath_sink = lambda layer, data: got.append((layer, data))
    svc.adapter.jobid = "J1"
    svc._record_swaths(1)
    svc._record_swaths(2)
    out = svc.live_swaths()
    assert calls == ["J1"]
    assert [layer for layer, _ in got] == [1, 2]
    assert out["swath_result"] == "CommandUnavailable" and out["swaths"] == []
    svc.adapter.jobid = "J2"  # a new job is asked again
    svc._record_swaths(1)
    assert calls == ["J1", "J2"]
