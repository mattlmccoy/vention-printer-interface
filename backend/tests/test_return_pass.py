"""Return-pass jetting (2026-12-10, Matt): with two pages per layer, jet page 1 on the way OUT and
page 2 on the way BACK instead of two outbound strokes. Meteor prints the reverse stroke when the
job is started bidirectional (single-pass scanning mode). Whether the reverse page needs its own
product detect at the far end is not documented, so that is a setting: a SIG_FORCEPD at the far end
("force_pd_far", default) or none. Off by default; verified on paper before use."""

from __future__ import annotations

from typing import Any

from test_meteor_remote import FakeMetPrint, _job  # noqa: F401
from test_meteor_wiring import Head

from vention_printer_interface.control.meteor_remote_adapter import RemoteApiMeteorAdapter
from vention_printer_interface.control.meteor_service import MeteorService
from vention_printer_interface.control.print_settings import (
    PRINTHEAD,
    PrintSettings,
    Step,
    compile_print,
)
from vention_printer_interface.control.safety import SafetyLimits
from vention_printer_interface.meteor_remote import MeteorClient
from vention_printer_interface.meteor_remote.protocol import Sig


class HomedHead(Head):
    """A printhead the controller has homed (real telemetry carries `referenced`)."""

    def snapshot(self) -> dict[str, Any]:
        snap = super().snapshot()
        snap["telemetry"]["referenced"] = {str(PRINTHEAD): True}
        return snap


def _plan(**kw: Any) -> PrintSettings:
    base = PrintSettings().to_dict()
    base.update({"paper_mode": True, "meteor_control": True, "meteor_trigger": "force_pd",
                 "pd_park_mm": 250.0, "printhead_end_mm": 900.0, "n_jet_passes": 2,
                 "return_pass_jetting": True, "spit_count": 0, "spit_interval_s": 0, **kw})
    base["printing"] = {**base["printing"], "n_layers": 1}
    return PrintSettings.bounded(base, SafetyLimits())


def _head_steps(steps: tuple[Step, ...]) -> list[tuple[str, float | None, int | None]]:
    """The printhead story of a layer: moves (target), triggers (park) and confirms (pass)."""
    out = []
    for s in steps:
        if s.phase != "printing":
            continue
        if s.kind == "move_abs" and s.axis == PRINTHEAD:
            out.append(("move", s.value, None))
        elif s.kind == "meteor_trigger":
            out.append(("trigger", s.value, s.pass_no))
        elif s.kind == "meteor_confirm":
            out.append(("confirm", None, s.pass_no))
    return out


def test_page_two_is_jetted_on_the_way_back() -> None:
    plan = _plan()
    assert _head_steps(compile_print(plan)) == [
        ("move", 250.0, None), ("trigger", 250.0, 0),   # park, page 1 trigger
        ("move", 900.0, None), ("confirm", None, 0),    # jet OUT, page 1 printed
        ("trigger", 900.0, 1),                           # page 2 trigger at the far end
        ("move", 250.0, None), ("confirm", None, 1),    # jet BACK, page 2 printed
        ("move", plan.printhead_home_mm, None),         # home once, at the end
    ]


def test_without_a_far_end_trigger_the_reverse_page_just_follows() -> None:
    plan = _plan(return_pass_trigger="none")
    assert _head_steps(compile_print(plan)) == [
        ("move", 250.0, None), ("trigger", 250.0, 0),
        ("move", 900.0, None), ("confirm", None, 0),
        ("move", 250.0, None), ("confirm", None, 1),    # straight back, jetting page 2
        ("move", plan.printhead_home_mm, None),
    ]


def test_return_pass_jetting_is_off_by_default_and_validated() -> None:
    assert PrintSettings().return_pass_jetting is False
    assert any("Meteor control" in r for r in _plan(meteor_control=False).validate())
    assert any("even" in r for r in _plan(n_jet_passes=3).validate())
    assert _plan().validate() == []


def test_the_job_is_started_bidirectional_when_return_pass_is_on(tmp_path) -> None:
    fake = FakeMetPrint()
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    try:
        a = RemoteApiMeteorAdapter(client, trigger="force_pd", temp_range_c=(35.0, 45.0))
        a.arm(_job(tmp_path, 2), bidirectional=True)
        start = [m for m in fake.received if m["cmd"] == "OperateJobReq"
                 and m["operate"] == "start"][-1]
        assert start.get("bidirectional") == "1" and start.get("firstscanforwards") == "1"
    finally:
        client.close()


def test_the_far_end_trigger_fires_a_software_pd_only_when_stopped_there() -> None:
    fake = FakeMetPrint()
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    head = HomedHead(pos=900.0, still=True)
    plan = _plan(meteor_trigger="external")  # outbound uses the hardware PD; return still forces
    svc = MeteorService(client, snapshot_fn=head.snapshot, plan_fn=lambda: plan,
                        job_fn=lambda: None)
    try:
        svc._connected = True
        svc.adapter.jobid = "J"
        step = next(s for s in compile_print(plan) if s.kind == "meteor_trigger" and s.pass_no == 1)
        svc.run_step(step)
        forced = [m for m in fake.received if m["cmd"] == "SetSignalReq"
                  and m["signalid"] == int(Sig.FORCEPD)]
        assert len(forced) == 1
        head.pos = 600.0  # not at the far end: refused, nothing fired
        try:
            svc.run_step(step)
            raise AssertionError("expected a refusal")
        except Exception as exc:  # noqa: BLE001
            assert "park" in str(exc).lower() or "far end" in str(exc).lower()
        assert len([m for m in fake.received if m["cmd"] == "SetSignalReq"
                    and m["signalid"] == int(Sig.FORCEPD)]) == 1
    finally:
        client.close()
