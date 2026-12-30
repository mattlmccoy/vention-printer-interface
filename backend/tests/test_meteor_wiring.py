"""Meteor Remote API wiring: compiler step kinds, the step machine's worker-thread execution, the
spit interlock / mid-print queue (MeteorService), and the manual-spit API.

Meteor control is opt-in: with it off a plan compiles exactly as before (the existing
test_print_settings.py fixtures pin that); these tests cover it ON.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_meteor_remote import FakeMetPrint
from test_print_controller import fast_plan, make, wait

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.meteor_service import MeteorService
from vention_printer_interface.control.print_settings import (
    METEOR_STEP_KINDS,
    PRINTHEAD,
    PhasePlan,
    PrintSettings,
    Step,
    compile_print,
)
from vention_printer_interface.control.safety import SafetyLimits
from vention_printer_interface.meteor_remote import MeteorClient, Sig, SpitInterlockError


def meteor_plan(**kw: Any) -> PrintSettings:
    base = PrintSettings(
        thin_precoat=PhasePlan(n_layers=0),
        printing=PhasePlan(layer_thickness_mm=1.0, feed_thickness_mm=0.4, n_layers=2),
        postcoat=PhasePlan(n_layers=0),
        meteor_control=True,
        spit_count=300,
        purge_position_mm=5.0,
    )
    return dataclasses.replace(base, **kw)


# ---------------------------------------------------------------- compiler
def test_meteor_off_emits_no_meteor_steps() -> None:
    assert not [s for s in compile_print(PrintSettings()) if s.kind in METEOR_STEP_KINDS]
    # spit_count alone does nothing without meteor_control (MetPrint isn't under our control)
    p = dataclasses.replace(PrintSettings(), spit_count=500)
    assert not [s for s in compile_print(p) if s.kind in METEOR_STEP_KINDS]


def test_meteor_on_compiles_arm_spit_trigger_confirm_end() -> None:
    steps = compile_print(meteor_plan())
    kinds = [s.kind for s in steps]
    assert [s.kind for s in steps if s.kind in METEOR_STEP_KINDS] == [
        "meteor_arm",
        *(["meteor_spit", "meteor_trigger", "meteor_confirm"] * 2),
        "meteor_end",
    ]
    assert steps[kinds.index("meteor_arm")].phase == "setup"
    for spit in (s for s in steps if s.kind == "meteor_spit"):
        i = spit.index
        # the spit happens only after the head has been driven to the spittoon AND stopped
        assert steps[i - 2].kind == "move_abs" and steps[i - 2].axis == PRINTHEAD
        assert steps[i - 2].value == 5.0 and steps[i - 1].kind == "wait"
        assert spit.value == 300 and spit.print_layer in (1, 2)
        assert steps[i + 1].kind == "dwell" and steps[i + 1].label == "spit settle"
    for trig in (s for s in steps if s.kind == "meteor_trigger"):
        out = steps[trig.index + 1]
        assert out.kind == "move_abs" and out.axis == PRINTHEAD and out.value == 900.0
        confirm = steps[trig.index + 3]
        assert steps[trig.index + 2].kind == "wait" and confirm.kind == "meteor_confirm"
        assert confirm.print_layer == trig.print_layer and confirm.value == 30.0
    assert steps[kinds.index("meteor_end")].phase == "finish"


def test_meteor_without_spit_still_triggers_and_confirms() -> None:
    steps = compile_print(meteor_plan(spit_count=0))
    kinds = [s.kind for s in steps]
    assert "meteor_spit" not in kinds and "nozzle purge" not in [s.label for s in steps]
    assert kinds.count("meteor_trigger") == 2 and kinds.count("meteor_confirm") == 2


def test_spit_every_n_layers_follows_the_purge_schedule() -> None:
    p = meteor_plan(printing=PhasePlan(layer_thickness_mm=1.0, feed_thickness_mm=0.4, n_layers=5),
                    purge_mode="every_n_layers", purge_every_n_layers=2)
    spits = [s.print_layer for s in compile_print(p) if s.kind == "meteor_spit"]
    assert spits == [1, 3, 5]


def test_meteor_validation_and_bounds() -> None:
    # multipass is fine under Meteor control now (the job's pages per layer must match; checked
    # when the job is armed)
    assert meteor_plan(n_jet_passes=2).validate() == []
    assert meteor_plan().validate() == []
    # a software PD counts the image from the park, so the park must be before the scan end
    bad = meteor_plan(meteor_trigger="force_pd", pd_park_mm=950.0, printhead_end_mm=900.0)
    assert any("software-PD park" in r for r in bad.validate())
    assert meteor_plan(meteor_trigger="force_pd", pd_park_mm=120.0).validate() == []
    b = PrintSettings.bounded(
        {"meteor_control": True, "spit_count": 99999, "meteor_trigger": "bogus",
         "spit_settle_s": -1, "meteor_confirm_timeout_s": 5000},
        SafetyLimits(),
    )
    assert b.meteor_control and b.spit_count == 65535 and b.meteor_trigger == "external"
    assert b.spit_settle_s == 0.0 and b.meteor_confirm_timeout_s == 600.0
    assert PrintSettings.from_dict(b.to_dict()) == b


# ---------------------------------------------------------------- step machine
def _sim_meteor_plan() -> PrintSettings:
    return dataclasses.replace(
        fast_plan(heater=False), meteor_control=True, spit_count=50, purge_position_mm=5.0,
        spit_settle_s=0.05,
    )


def test_print_runs_meteor_steps_off_the_poll_thread() -> None:
    rc, c, _t = make()
    ran: list[tuple[str, str]] = []
    events: list[tuple[str, dict[str, Any]]] = []
    aborted: list[bool] = []

    def exec_(step: Step) -> dict[str, Any]:
        ran.append((step.kind, threading.current_thread().name))
        time.sleep(0.05)  # a network call: must not stall the poll thread
        return {"ok": step.kind}

    rc.meteor_exec, rc.meteor_abort = exec_, lambda: aborted.append(True)
    rc.on_event = lambda label, data: events.append((label, data))
    try:
        c.arm()
        rc.start(_sim_meteor_plan())
        assert wait(lambda: rc.snapshot()["state"] == "done"), rc.snapshot()
    finally:
        c.stop()
    assert [k for k, _ in ran] == ["meteor_arm", "meteor_spit", "meteor_trigger",
                                   "meteor_confirm", "meteor_end"]
    assert all(name.startswith("meteor-step") for _, name in ran)
    meteor_events = [d for lbl, d in events if lbl == "meteor"]
    assert [d["kind"] for d in meteor_events] == [k for k, _ in ran]
    assert meteor_events[2]["print_layer"] == 1 and meteor_events[2]["ok"] == "meteor_trigger"
    assert not aborted


def test_meteor_failure_faults_the_print_and_cleans_up() -> None:
    rc, c, _t = make()
    aborted = threading.Event()

    def exec_(step: Step) -> dict[str, Any]:
        if step.kind == "meteor_confirm":
            raise RuntimeError("layer 1 not printed (last state 'Pending')")
        return {}

    rc.meteor_exec, rc.meteor_abort = exec_, aborted.set
    try:
        c.arm()
        rc.start(_sim_meteor_plan())
        assert wait(lambda: rc.snapshot()["state"] == "fault"), rc.snapshot()
        assert "meteor_confirm" in rc.snapshot()["reason"]
        assert "not printed" in rc.snapshot()["reason"]
        assert aborted.wait(3)
    finally:
        c.stop()


def test_meteor_plan_refused_without_connection() -> None:
    rc, c, _t = make()
    try:
        c.arm()
        with pytest.raises(RuntimeError, match="no Meteor Remote API"):
            rc.start(_sim_meteor_plan())
    finally:
        c.stop()


# ---------------------------------------------------------------- service: interlock + queue
class Head:
    def __init__(self, pos: float | None = 5.0, still: bool = True,
                 referenced: bool | None = None) -> None:
        self.pos, self.still, self.referenced = pos, still, referenced

    def snapshot(self) -> dict[str, Any]:
        tel: dict[str, Any] = {"positions": {str(PRINTHEAD): self.pos},
                               "motion_complete": {str(PRINTHEAD): self.still}}
        if self.referenced is not None:  # the real controller always sends it
            tel["referenced"] = {str(PRINTHEAD): self.referenced}
        return {"telemetry": tel}


@pytest.fixture()
def fake() -> FakeMetPrint:
    return FakeMetPrint()


@pytest.fixture()
def svc(fake: FakeMetPrint) -> Iterator[tuple[MeteorService, Head]]:
    head = Head()
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    s = MeteorService(client, snapshot_fn=head.snapshot, plan_fn=meteor_plan, job_fn=lambda: None)
    yield s, head
    client.close()


def spits(fake: FakeMetPrint) -> list[int]:
    return [m["signalstate"] for m in fake.received
            if m["cmd"] == "SetSignalReq" and m["signalid"] == int(Sig.SPIT)]


def test_spit_interlock(svc: tuple[MeteorService, Head], fake: FakeMetPrint) -> None:
    s, head = svc
    head.pos = 450.0  # over the bed
    with pytest.raises(SpitInterlockError, match="refusing"):
        s.spit(100, "manual")
    head.pos, head.still = 5.5, False  # at the spittoon but still moving
    with pytest.raises(SpitInterlockError, match="moving"):
        s.spit(100, "manual")
    head.pos = None
    with pytest.raises(SpitInterlockError, match="unknown"):
        s.spit(100, "manual")
    assert spits(fake) == []  # nothing ever fired
    head.pos, head.still = 5.5, True
    rec = s.spit(100, "manual")
    assert rec.position_mm == 5.5 and spits(fake) == [100]


def test_queued_spit_fires_at_next_spittoon_stop(
    svc: tuple[MeteorService, Head], fake: FakeMetPrint
) -> None:
    s, head = svc
    s.queue_spit(400)
    trig = Step(0, "printing", 3, "meteor_trigger", print_layer=1)
    # head parked away from the spittoon at the trigger: the queued spit is deferred, not lost
    head.pos = 250.0
    out = s.run_step(trig)
    assert "spit_deferred" in out and s.pending_spit == 400 and spits(fake) == []
    # next scheduled spit window merges it (max of scheduled and requested counts)
    head.pos = 5.0
    out = s.run_step(Step(1, "printing", 4, "meteor_spit", PRINTHEAD, 300.0, "spit",
                          print_layer=2))
    assert out["spit_count"] == 400 and "manual" in out["reason"] and s.pending_spit is None
    # a queued spit at a trigger WHILE over the spittoon fires right there
    s.queue_spit(150)
    assert s.run_step(trig)["spit_count"] == 150
    assert spits(fake) == [400, 150]


# ---------------------------------------------------------------- API
def _job(root: Path, layers: int = 1) -> Path:
    d = root / "jobs" / "20261208_000000_T"
    d.mkdir(parents=True)
    (d / "job_info.json").write_text(json.dumps({"job_name": "T", "layer_count": layers}))
    for n in range(1, layers + 1):
        Image.new("L", (40, 10), 255).save(d / f"T_Page{n}_Clr1.tif", compression="tiff_lzw")
    return d


@pytest.fixture()
def api(tmp_path: Path, fake: FakeMetPrint) -> Iterator[TestClient]:
    app = create_app(
        backend="none", experiments_root=tmp_path, poll_interval_s=0.05, print_min_wait_s=0.1,
        print_step_timeout_s=5.0, jobs_roots=[tmp_path / "jobs"],
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
    )
    with TestClient(app) as c:
        yield c


def test_api_meteor_telemetry_and_status(api: TestClient) -> None:
    tel = api.get("/api/meteor/telemetry").json()
    assert tel["enabled"] and tel["reachable"] and tel["head_temp_c"] == pytest.approx(40.2)
    assert tel["printhead_mm"] is None and tel["at_spittoon"] is False
    st = api.get("/api/meteor/status").json()
    assert st["remote_api"] is True and st["backend"] == "remote_api" and not st["ready"]


def test_api_manual_spit_idle_is_interlocked_then_parks(
    api: TestClient, fake: FakeMetPrint
) -> None:
    r = api.post("/api/meteor/spit", json={"count": 120})
    assert r.status_code == 409 and "position unknown" in r.json()["detail"]
    assert api.post("/api/connect", json={"backend": "simulated"}).status_code == 200
    for _ in range(100):
        if api.get("/api/status").json()["controller"]["telemetry"]:
            break
        time.sleep(0.02)
    assert api.post("/api/arm").status_code == 200
    api.put("/api/print-settings", json={"purge_position_mm": 20.0, "printhead_start_mm": 20.0})
    r = api.post("/api/meteor/spit", json={"count": 120})
    assert r.status_code == 409 and "homed" in r.json()["detail"]  # fresh link: never homed
    assert api.post("/api/motion/home", json={"axes": [3]}).status_code == 200
    for _ in range(200):  # the home settles before the axis counts as referenced
        if api.get("/api/status").json()["controller"]["telemetry"]["referenced"]["3"]:
            break
        time.sleep(0.05)
    r = api.post("/api/meteor/spit", json={"count": 120})
    assert r.status_code == 409 and "refusing" in r.json()["detail"]  # head at home, not 20 mm
    r = api.post("/api/meteor/spit", json={"count": 120, "park": True})
    assert r.status_code == 200, r.json()
    assert r.json()["fired"] and abs(r.json()["position_mm"] - 20.0) <= 2.0
    assert spits(fake) == [120]


def test_api_spit_during_print_needs_confirmation(api: TestClient, fake: FakeMetPrint,
                                                  tmp_path: Path) -> None:
    import test_api_print as tap

    tap.connect_arm(api)
    jd = _job(tmp_path, layers=1)
    assert api.post("/api/jobs/select", json={"path": str(jd)}).status_code == 200
    plan = {**tap.FAST, "heater_enabled": False, "meteor_control": True, "spit_count": 0,
            "meteor_confirm_timeout_s": 3}
    assert api.put("/api/print-settings", json=plan).status_code == 200
    fake.docs[0] = "Printed"
    r = api.post("/api/print/start", json={**tap.START, "accept_prime_risk": True})
    assert r.status_code == 200, r.json()
    r = api.post("/api/meteor/spit", json={"count": 80})
    assert r.status_code == 409 and "confirm" in r.json()["detail"]
    r = api.post("/api/meteor/spit", json={"count": 80, "confirm_during_print": True})
    assert r.status_code == 200 and r.json()["queued"] is True
    assert api.get("/api/meteor/telemetry").json()["pending_spit"] == 80
    final = tap.wait_print(api, "done")
    assert final["state"] == "done", final
    sent = [m["cmd"] for m in fake.received]
    assert "AddPrintJobReq" in sent and "PrintJobSingleStateReq" in sent
    assert [m["operate"] for m in fake.received if m["cmd"] == "OperateJobReq"][-2:] == [
        "stop", "delete"]


# ---------------------------------------------------------------- targeted spit + timed clean
def signals(fake: FakeMetPrint) -> list[tuple[int, int, int, int]]:
    """(sig, pcc, hdc, state) for every SetSignalReq."""
    return [(m["signalid"] & 0xFF, (m["signalid"] >> 16) & 0xFF, (m["signalid"] >> 8) & 0xFF,
             m["signalstate"]) for m in fake.received if m["cmd"] == "SetSignalReq"]


def wait_clean(s: MeteorService, timeout: float = 5.0) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end and s.clean_running:
        time.sleep(0.02)
    st = s.clean_status()
    assert st is not None
    return st


def test_targeted_spit_at_temporary_frequency(
    svc: tuple[MeteorService, Head], fake: FakeMetPrint
) -> None:
    s, _head = svc
    s.base_freq_hz = 9000
    rec = s.spit(500, "manual", pcc=1, hdc=2, freq_hz=5000)
    assert "HDC 1:2" in rec.reason and "5000 Hz" in rec.reason
    assert signals(fake) == [(Sig.SET_TICKLE_FREQ, 0, 0, 5000), (Sig.SPIT, 1, 2, 500),
                             (Sig.SET_TICKLE_FREQ, 0, 0, 9000)]  # base restored after the spit


def test_clean_chunks_restores_frequency_and_logs(
    svc: tuple[MeteorService, Head], fake: FakeMetPrint
) -> None:
    s, _head = svc
    s.base_freq_hz = 9000
    s.start_clean(0.5, 1000)  # 500 fires, one chunk (<= 1 s of fires)
    st = wait_clean(s)
    assert st["state"] == "done" and st["fired"] == 500 and st["target"] == "all heads"
    assert signals(fake) == [(Sig.SET_TICKLE_FREQ, 0, 0, 1000), (Sig.SPIT, 0, 0, 500),
                             (Sig.SET_TICKLE_FREQ, 0, 0, 9000)]
    assert s.spits[-1].count == 500 and s.spits[-1].reason.startswith("clean 0.5s @ 1000 Hz")


def test_clean_cancel_and_interlock(svc: tuple[MeteorService, Head], fake: FakeMetPrint) -> None:
    s, head = svc
    head.pos = 300.0
    with pytest.raises(SpitInterlockError):
        s.start_clean(1.0, 1000)
    assert signals(fake) == []
    head.pos = 5.0
    s.start_clean(5.0, 200)  # 1000 fires in 200-fire (1 s) chunks
    time.sleep(0.3)
    with pytest.raises(RuntimeError, match="clean is running"):
        s.spit(10, "manual")
    s.cancel_clean()
    st = wait_clean(s)
    assert st["state"] == "cancelled" and st["fired"] == 200
    # carriage leaves the spittoon mid-clean -> stops before the next chunk
    s.start_clean(5.0, 200)
    time.sleep(0.2)
    head.pos = 400.0
    st = wait_clean(s, 3)
    assert st["state"] == "failed" and "left the spittoon" in st["error"] and st["fired"] == 200
    with pytest.raises(ValueError):
        s.start_clean(500, 1000)


def test_operator_attested_position_only_when_unknown(
    svc: tuple[MeteorService, Head], fake: FakeMetPrint
) -> None:
    s, head = svc
    head.pos = None  # controller not connected
    with pytest.raises(SpitInterlockError, match="unknown"):
        s.spit(50, "manual")
    rec = s.spit(50, "manual", attested=True)
    assert "position confirmed by operator" in rec.reason
    head.pos = 400.0  # a real position exists and is away: the attestation is ignored
    with pytest.raises(SpitInterlockError, match="refusing"):
        s.spit(50, "manual", attested=True)
    head.pos = None
    job = s.start_clean(0.2, 1000, attested=True)
    assert "confirmed by operator" in job["target"]
    assert wait_clean(s)["state"] == "done"
    assert [x[3] for x in signals(fake) if x[0] == Sig.SPIT] == [50, 200]


def test_print_records_the_head_setup_in_the_run(fake: FakeMetPrint, tmp_path: Path) -> None:
    """A print's run carries Meteor's head setup (waveform, voltages) from the cfg, and the
    Runs list shows it."""
    import test_api_print as tap
    from test_meteor_control import CFG

    wf = tmp_path / "GC44-Aquinox6-7LCB-CONFIDENTIAL.txt"
    wf.write_text("waveform")
    cfg = tmp_path / "Test.cfg"
    cfg.write_text(CFG.format(wf1=wf, wf21=wf), encoding="utf-8")
    app = create_app(
        backend="none", experiments_root=tmp_path, poll_interval_s=0.05, print_min_wait_s=0.1,
        print_step_timeout_s=5.0, jobs_roots=[tmp_path / "jobs"], meteor_cfg=cfg,
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
    )
    with TestClient(app) as api:
        tap.connect_arm(api)
        jd = _job(tmp_path, layers=1)
        assert api.post("/api/jobs/select", json={"path": str(jd)}).status_code == 200
        plan = {**tap.FAST, "heater_enabled": False, "meteor_control": True, "spit_count": 0,
                "meteor_confirm_timeout_s": 3}
        assert api.put("/api/print-settings", json=plan).status_code == 200
        fake.docs[0] = "Printed"
        r = api.post("/api/print/start", json={**tap.START, "accept_prime_risk": True})
        assert r.status_code == 200, r.json()
        assert tap.wait_print(api, "done")["state"] == "done"
        runs = api.get("/api/recordings").json()["runs"]
    run = next(r for r in runs if r.get("meteor_heads"))
    (hd,) = run["meteor_heads"]
    assert hd["waveform"] == "GC44-Aquinox6-7LCB-CONFIDENTIAL.txt" and hd["head_voltage"] == 26
    assert hd["voltage_adj"] == [0.813, 1.063, 1.75, 1.563]
    meta = json.loads((tmp_path / run["run"] / "metadata.json").read_text())
    assert meta["experiment"]["meteor_heads"]["cfg_path"] == str(cfg)


def test_spit_defaults_to_1500_and_only_fires_under_meteor_control() -> None:
    from vention_printer_interface.control.print_settings import PrintSettings, compile_print

    assert PrintSettings().spit_count == 1500
    assert PrintSettings.from_dict({}).spit_count == 1500
    assert PrintSettings.from_dict({"spit_count": 0}).spit_count == 0  # still switchable off
    # Meteor off (the default): the 1500 changes nothing, no spit step is compiled
    assert not [s for s in compile_print(PrintSettings()) if s.kind == "meteor_spit"]


def test_interlayer_spit_setting_and_the_head_waits_at_the_spittoon() -> None:
    from vention_printer_interface.control.print_settings import (
        PRINTHEAD,
        PrintSettings,
        compile_print,
    )

    assert PrintSettings().spit_interval_s == 2.5
    from vention_printer_interface.control.safety import SafetyLimits
    assert PrintSettings.bounded({"spit_interval_s": 999}, SafetyLimits()).spit_interval_s == 60.0
    assert PrintSettings.bounded({"spit_interval_s": -1}, SafetyLimits()).spit_interval_s == 0.0
    plan = PrintSettings(meteor_control=True, paper_mode=True, purge_position_mm=12.0)
    moves = [s.value for s in compile_print(plan) if s.kind == "move_abs" and s.axis == PRINTHEAD]
    assert moves[-1] == 12.0  # parks over the spittoon between passes, not at home
    off = PrintSettings(meteor_control=True, paper_mode=True, purge_position_mm=12.0,
                        spit_interval_s=0.0)
    moves = [s.value for s in compile_print(off) if s.kind == "move_abs" and s.axis == PRINTHEAD]
    assert moves[-1] == off.printhead_home_mm


def test_prime_spits_repeat_before_the_pass_and_keep_wet_has_its_own_count() -> None:
    # Lab 2026-12-15: "we might want to jet 2 or 3 times before the pass"
    from vention_printer_interface.control.print_settings import PrintSettings, compile_print
    from vention_printer_interface.control.safety import SafetyLimits

    assert PrintSettings().prime_repeats == 1 and PrintSettings().interlayer_spit_count == 1500
    plan = PrintSettings(meteor_control=True, paper_mode=True, spit_count=800, prime_repeats=3,
                         spit_settle_s=0.3)
    steps = compile_print(plan)
    trig = next(i for i, s in enumerate(steps) if s.kind == "meteor_trigger")
    window = [s for s in steps[:trig] if s.kind in ("meteor_spit", "dwell")][-6:]
    assert [(s.kind, s.value) for s in window] == [("meteor_spit", 800.0), ("dwell", 0.3)] * 3
    b = PrintSettings.bounded({"prime_repeats": 99, "interlayer_spit_count": -5}, SafetyLimits())
    assert b.prime_repeats == 10 and b.interlayer_spit_count == 0


# Jet & clean pop-out (lab 2026-12-15): "jet and clean when not over the spittoon for
# maintenance purposes ... without confirm". The position is still read and logged.
def test_anywhere_spit_and_clean_fire_off_the_spittoon(
    svc: tuple[MeteorService, Head], fake: FakeMetPrint
) -> None:
    s, head = svc
    head.pos = 450.0  # over the bed: refused normally, allowed with anywhere
    with pytest.raises(SpitInterlockError, match="refusing"):
        s.spit(100, "manual")
    rec = s.spit(100, "manual", anywhere=True)
    assert rec.position_mm == 450.0 and "anywhere" in rec.reason and spits(fake) == [100]
    s.start_clean(0.5, 1000, anywhere=True)
    st = wait_clean(s)
    assert st["state"] == "done" and st["fired"] == 500 and "anywhere" in st["target"]
    assert s.spits[-1].position_mm == 450.0


def test_api_anywhere_jets_off_spittoon_idle_but_not_while_printing(
    api: TestClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    import test_api_print as tap

    tap.connect_arm(api)
    api.put("/api/print-settings", json={"purge_position_mm": 20.0, "printhead_start_mm": 20.0})
    r = api.post("/api/meteor/spit", json={"count": 120, "anywhere": True})
    assert r.status_code == 200, r.json()
    assert r.json()["fired"] and spits(fake) == [120]
    jd = _job(tmp_path, layers=1)
    assert api.post("/api/jobs/select", json={"path": str(jd)}).status_code == 200
    plan = {**tap.FAST, "heater_enabled": False, "meteor_control": True, "spit_count": 0,
            "meteor_confirm_timeout_s": 3}
    assert api.put("/api/print-settings", json=plan).status_code == 200
    fake.docs[0] = "Printed"
    r = api.post("/api/print/start", json={**tap.START, "accept_prime_risk": True})
    assert r.status_code == 200
    r = api.post("/api/meteor/spit",
                 json={"count": 80, "anywhere": True, "confirm_during_print": True})
    assert r.status_code == 409 and "printing" in r.json()["detail"]
    r = api.post("/api/meteor/clean", json={"duration_s": 1, "freq_hz": 1000, "anywhere": True,
                                             "confirm_during_print": True})
    assert r.status_code == 409
    tap.wait_print(api, "done")


class _VoltFake(FakeMetPrint):
    """FakeMetPrint that answers GetCalibrationReq with live head voltages (real shape:
    plane -> head -> "Vi,off1,off2,off3,off4,...")."""

    def __init__(self) -> None:
        super().__init__()
        self.hv: dict | None = {"1": {"1": "26.6,0.8,1.1,1.8,1.6,0,0,0"}}

    def _reply(self, m: dict) -> dict:
        base = super()._reply(m)
        if m["cmd"] == "GetCalibrationReq":
            if self.hv is None:
                return {"cmd": "ErrorMessage", "sn": m["sn"], "reason": "x",
                        "result": "CommandUnavailable"}
            base["HeadVoltages"] = json.loads(json.dumps(self.hv))
        return base


def test_each_jet_pass_logs_the_head_voltage_and_temperature() -> None:
    """Crosstalk hunt (Matt 2026-12-22): each confirmed page's run event carries the head's live
    drive voltage and its latest temperature, so a misfiring pass can be matched to head state."""
    fake = _VoltFake()
    head = Head()
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    s = MeteorService(client, snapshot_fn=head.snapshot, plan_fn=meteor_plan, job_fn=lambda: None)
    s.head_temps_fn = lambda: {"1:1:1": 40.2}
    fake.docs[0] = "Printed"
    try:
        s.adapter.jobid, s.adapter.pages_per_layer = "J", 1  # layer 1 = doc 0, Printed
        out = s.run_step(Step(0, "printing", 5, "meteor_confirm", value=2.0, print_layer=1))
        assert out["head_v"] == {"1:1": 26.6}
        assert out["head_c"] == {"1:1:1": 40.2}
        # a failed read is logged, never a print fault
        fake.hv = None
        out = s.run_step(Step(1, "printing", 5, "meteor_confirm", value=2.0, print_layer=1))
        assert "head_v" not in out and "head_state_error" in out
        assert out["head_c"] == {"1:1:1": 40.2}
    finally:
        client.close()


def test_the_operator_feeds_the_health_temperatures_to_the_jet_pass_log(
    fake: FakeMetPrint, tmp_path: Path
) -> None:
    app = create_app(
        backend="none", experiments_root=tmp_path, jobs_roots=[tmp_path / "jobs"],
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
    )
    with TestClient(app):
        app.state.meteor_health.latest = {"1:1:1": 41.5}
        assert app.state.meteor.head_temps_fn() == {"1:1:1": 41.5}


def test_meteor_page_errors_list_each_distinct_error_once(
    svc: tuple[MeteorService, Head],
) -> None:
    s, _ = svc
    s.client._handle_downlink({"cmd": "PrintEngineError", "error": "head fault"})
    for ms in range(40):  # more than the page's 30 rows
        s.client._handle_downlink({"cmd": "PrintEngineError", "error":
                                   f"[077b4] 22-12-2026 11:39:54.{ms:03d} *** open failed"})
    assert [(e["text"][-11:], e["count"]) for e in s.telemetry()["errors"]] == [
        ("head fault", 1), ("open failed", 40)]
