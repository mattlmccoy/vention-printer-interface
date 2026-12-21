"""Unblocker (Matt 2026-12-17): bursts of spits on every nozzle, at a chosen waveform slot,
frequency and drive voltage, to shake loose a blocked nozzle plate over the spittoon. Everything
it changes (voltage, spit frequency, temporary spit waveform) is put back however the program ends.

Runs against FakeMetPrint only: no head was fitted when this was written.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_meteor_remote import FakeMetPrint
from test_meteor_wiring import Head, meteor_plan

from vention_printer_interface.control.meteor_service import MeteorService
from vention_printer_interface.control.unblocker import (
    MAX_FIRES,
    Unblocker,
    UnblockerError,
    UnblockerProgram,
)
from vention_printer_interface.meteor_remote import MeteorClient, Sig


class FakeHeads(FakeMetPrint):
    """FakeMetPrint plus live head voltages (Meteor's Setup › Voltage Adjustment)."""

    def __init__(self) -> None:
        super().__init__()
        self.hv = {"1": {"1": "21,0.8,1.1,1.8,1.6,0,0,0"}}
        self.refuse_voltages = False
        self.step_v: float | None = None  # real Meteor stores 0.1 V steps (bench: 26.65 -> 26.7)

    def _reply(self, m: dict) -> dict:
        base = super()._reply(m)
        if m["cmd"] == "GetCalibrationReq":
            base["HeadVoltages"] = json.loads(json.dumps(self.hv))
        if m["cmd"] == "UpdateCalibrationReq" and "HeadVoltages" in m:
            if self.refuse_voltages:
                base["result"] = "CommandUnavailable"
            else:
                for p, heads in m["HeadVoltages"].items():
                    for h, v in heads.items():
                        if self.step_v:
                            first, *rest = v.split(",")
                            n = int(float(first) / self.step_v + 0.5 + 1e-9)  # half up
                            v = ",".join([f"{n * self.step_v:g}", *rest])
                        self.hv.setdefault(p, {})[h] = v
        return base


@pytest.fixture()
def fake() -> FakeHeads:
    return FakeHeads()


@pytest.fixture()
def rig(fake: FakeHeads, tmp_path: Path) -> Iterator[tuple[Unblocker, MeteorService, Head]]:
    head = Head(pos=5.0)
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    s = MeteorService(client, snapshot_fn=head.snapshot, plan_fn=meteor_plan, job_fn=lambda: None,
                      base_freq_hz=9000)
    u = Unblocker(s, restore_path=tmp_path / ".unblocker_restore.json",
                  cap_fn=lambda pcc, hdc, offsets: 26.6, wait_fn=lambda s_: False)
    yield u, s, head
    client.close()


def _spits(fake: FakeMetPrint) -> list[tuple[int, int]]:
    """(fires, waveform slot) of every SIG_SPIT sent."""
    return [(m["signalstate"], m["signalid"] >> 24) for m in fake.received
            if m["cmd"] == "SetSignalReq" and m["signalid"] & 0xFF == int(Sig.SPIT)]


def _freqs(fake: FakeMetPrint) -> list[int]:
    return [m["signalstate"] for m in fake.received
            if m["cmd"] == "SetSignalReq" and m["signalid"] & 0xFF == int(Sig.SET_TICKLE_FREQ)]


def _prog(**kw: Any) -> UnblockerProgram:
    base: dict[str, Any] = dict(slot=0, freq_hz=7000, burst_s=1.4, rest_s=5.0, bursts=3,
                                voltage=None, max_hz=7102.0)
    return UnblockerProgram(**{**base, **kw})


def test_program_fires_bursts_sized_in_seconds_and_restores_frequency(rig, fake) -> None:
    u, _, _ = rig
    st = u.run(_prog())
    assert st["state"] == "done" and st["bursts_done"] == 3
    assert _spits(fake) == [(9800, 0)] * 3  # 7 kHz x 1.4 s on the print waveform
    assert _freqs(fake) == [7000, 9000]  # set once, back to the base after


def test_library_slot_spits_on_it_then_reloads_the_print_waveform(rig, fake) -> None:
    u, _, _ = rig
    u.run(_prog(slot=11, freq_hz=44000, bursts=2, max_hz=46875.0))
    assert _spits(fake) == [(61600, 11), (61600, 11), (1, 255)]


def test_voltage_is_raised_for_the_program_and_put_back(rig, fake, tmp_path) -> None:
    u, _, _ = rig
    seen: list[str] = []
    u.on_burst = lambda i: seen.append(fake.hv["1"]["1"])  # what the head had during each burst
    st = u.run(_prog(voltage=25.0, bursts=2))
    assert seen == ["25,0.8,1.1,1.8,1.6,0,0,0"] * 2  # row trims untouched
    assert fake.hv["1"]["1"] == "21,0.8,1.1,1.8,1.6,0,0,0"
    assert st["restored"] is True and not (tmp_path / ".unblocker_restore.json").exists()


def test_refuses_what_it_cannot_do_safely(rig, fake) -> None:
    u, _, _ = rig
    with pytest.raises(UnblockerError, match="overclocked"):
        u.check(_prog(freq_hz=9000))  # above the waveform's 7.1 kHz
    with pytest.raises(UnblockerError, match="unknown"):
        u.check(_prog(max_hz=None))  # no limit known: enter the clock period first
    with pytest.raises(UnblockerError, match=str(MAX_FIRES)):
        u.check(_prog(slot=11, freq_hz=46000, burst_s=1.5, max_hz=46875.0))  # 69,000 fires
    with pytest.raises(UnblockerError, match="26.6"):
        u.run(_prog(voltage=27.0))  # above the head's drive limit
    assert _spits(fake) == [] and fake.hv["1"]["1"].startswith("21,")


def test_hot_head_aborts_and_still_restores_everything(rig, fake) -> None:
    u, _, _ = rig
    u.on_burst = lambda i: setattr(fake, "temp_tenths", 460 if i == 1 else 402)
    st = u.run(_prog(voltage=25.0, bursts=5))
    assert st["state"] == "aborted" and "46.0" in st["reason"] and st["bursts_done"] == 2
    assert fake.hv["1"]["1"].startswith("21,") and _freqs(fake)[-1] == 9000


def test_unreadable_temperature_aborts(rig, fake) -> None:
    u, _, _ = rig
    fake.temp_tenths = 0  # unpowered head / no reading: not a temperature
    st = u.run(_prog())
    assert st["state"] == "aborted" and "temperature" in st["reason"] and _spits(fake) == []


def test_new_meteor_error_aborts(rig, fake) -> None:
    u, s, _ = rig
    u.on_burst = lambda i: s.client.errors.append((1e12, "PCC 1: head fault")) if i == 0 else None
    st = u.run(_prog(bursts=3))
    assert st["state"] == "aborted" and "head fault" in st["reason"] and st["bursts_done"] == 1


def test_head_off_the_spittoon_fires_nothing(rig, fake) -> None:
    u, _, head = rig
    head.pos = 250.0
    st = u.run(_prog())
    assert st["state"] == "failed" and "spittoon" in st["reason"] and _spits(fake) == []


def test_stop_ends_after_the_current_burst(rig, fake) -> None:
    u, _, _ = rig
    u.on_burst = lambda i: u.stop()
    st = u.run(_prog(bursts=4))
    assert st["state"] == "stopped" and st["bursts_done"] == 1


def test_other_spits_wait_while_it_runs(rig, fake) -> None:
    u, s, _ = rig
    blocked: list[str] = []

    def try_manual(i: int) -> None:
        try:
            s.spit(10, "manual")
        except RuntimeError as exc:
            blocked.append(str(exc))
    u.on_burst = try_manual
    u.run(_prog(bursts=1))
    assert blocked and "unblocker" in blocked[0]
    assert _spits(fake) == [(9800, 0)]


def test_voltages_saved_before_a_crash_are_restored_later(rig, fake, tmp_path) -> None:
    u, _, _ = rig
    (tmp_path / ".unblocker_restore.json").write_text(json.dumps(
        {"HeadVoltages": {"1": {"1": "21,0.8,1.1,1.8,1.6,0,0,0"}}}))
    fake.hv["1"]["1"] = "26,0.8,1.1,1.8,1.6,0,0,0"  # left raised by a crashed run
    assert u.status()["pending_restore"] is True
    u.restore_saved()
    assert fake.hv["1"]["1"].startswith("21,") and u.status()["pending_restore"] is False


def test_failed_voltage_restore_keeps_the_saved_file(rig, fake, tmp_path) -> None:
    u, _, _ = rig
    u.on_burst = lambda i: setattr(fake, "refuse_voltages", True)  # Setup window opened mid-run
    st = u.run(_prog(voltage=25.0, bursts=1))
    assert st["restored"] is False and "voltage" in st["restore_error"]
    assert (tmp_path / ".unblocker_restore.json").exists()  # restore later from the banner


def test_head_off_the_spittoon_never_touches_the_voltage(rig, fake) -> None:
    u, _, head = rig
    head.pos = 250.0
    before = [m for m in fake.received if m["cmd"] == "UpdateCalibrationReq"]
    st = u.run(_prog(voltage=25.0))
    assert st["state"] == "failed" and "spittoon" in st["reason"]
    assert [m for m in fake.received if m["cmd"] == "UpdateCalibrationReq"] == before
    assert _freqs(fake) == []  # nothing changed, so nothing to put back


def test_max_voltage_takes_each_head_to_its_own_limit(fake, tmp_path) -> None:
    fake.hv = {"1": {"1": "21,0.8,1.1,1.8,1.6,0,0,0", "2": "21,0.2,0.2,0.2,0.2,0,0,0"}}
    head = Head(pos=5.0)
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    s = MeteorService(client, snapshot_fn=head.snapshot, plan_fn=meteor_plan, job_fn=lambda: None,
                      base_freq_hz=9000)
    caps = {(1, 1): 26.6, (1, 2): 27.5}
    u = Unblocker(s, restore_path=tmp_path / ".r.json", cap_fn=lambda p, h, o: caps[(p, h)],
                  wait_fn=lambda s_: False)
    seen: list[dict] = []
    u.on_burst = lambda i: seen.append(json.loads(json.dumps(fake.hv)))
    st = u.run(_prog(max_voltage=True, bursts=1))
    client.close()
    assert seen[0]["1"]["1"].startswith("26.6,") and seen[0]["1"]["2"].startswith("27.5,")
    assert fake.hv["1"]["1"].startswith("21,") and fake.hv["1"]["2"].startswith("21,")
    assert st["restored"] is True


def test_before_step_runs_first_and_a_failed_restart_fires_nothing(rig, fake) -> None:
    u, _, _ = rig
    order: list[str] = []
    u.on_burst = lambda i: order.append(f"burst{i}")
    st = u.run(_prog(bursts=1), before=lambda: order.append("restart"))
    assert order == ["restart", "burst0"] and st["state"] == "done"

    def boom() -> None:
        raise RuntimeError("Meteor did not come back")
    st = u.run(_prog(bursts=1), before=boom)
    assert st["state"] == "failed" and "come back" in st["reason"]
    assert _spits(fake) == [(9800, 0)]  # only the first run's burst


def test_max_voltage_between_meteor_steps_runs_and_never_exceeds_the_cap(fake, tmp_path) -> None:
    # bench 2026-12-21: cap 26.65 V, Meteor stored 26.7 V, the run stopped at 0/5 bursts
    fake.step_v = 0.1
    head = Head(pos=5.0)
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    s = MeteorService(client, snapshot_fn=head.snapshot, plan_fn=meteor_plan, job_fn=lambda: None,
                      base_freq_hz=9000)
    u = Unblocker(s, restore_path=tmp_path / ".r.json", cap_fn=lambda p, h, o: 26.65,
                  wait_fn=lambda s_: False)
    seen: list[float] = []
    u.on_burst = lambda i: seen.append(float(fake.hv["1"]["1"].split(",")[0]))
    st = u.run(_prog(max_voltage=True, bursts=2))
    client.close()
    assert st["state"] == "done", st
    assert seen == [26.6, 26.6]  # rounded DOWN to Meteor's step: never above the cap
