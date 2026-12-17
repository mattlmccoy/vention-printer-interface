"""Idle auto-spit (2026-12-10, Matt): while the printhead sits parked over the spittoon and no print
runs, spit N per nozzle every T seconds to keep the nozzles wet. It never moves the printhead and
reuses the spit interlock, so it can only fire over the spittoon."""

from __future__ import annotations

import pytest
from test_meteor_wiring import Head, fake, spits, svc  # noqa: F401  (pytest fixtures)

from vention_printer_interface.control.meteor_service import MeteorService, SpitInterlockError


def test_auto_spit_is_off_by_default_and_never_fires(svc: tuple[MeteorService, Head], fake) -> None:  # noqa: F811
    s, _ = svc
    assert s.auto_spit_state()["enabled"] is False
    assert s.auto_spit_tick(0.0) is None and s.auto_spit_tick(1000.0) is None
    assert spits(fake) == []


def test_auto_spit_fires_every_interval_only_over_the_spittoon(
    svc: tuple[MeteorService, Head], fake  # noqa: F811
) -> None:
    s, head = svc
    s.configure_auto_spit(enabled=True, interval_s=10.0, count=50)
    head.pos, head.still = 5.5, True  # parked over the spittoon
    assert s.auto_spit_tick(0.0) is not None
    assert s.auto_spit_tick(5.0) is None  # not due yet
    assert s.auto_spit_tick(10.0) is not None
    head.pos = 450.0  # over the bed: waits, never fires
    assert s.auto_spit_tick(25.0) is None
    assert "spittoon" in s.auto_spit_state()["waiting"]
    head.pos, head.still = 5.5, False  # back but still moving: waits
    assert s.auto_spit_tick(26.0) is None
    head.still = True
    assert s.auto_spit_tick(27.0) is not None
    assert spits(fake) == [50, 50, 50]


def test_auto_spit_never_fires_during_a_print(svc: tuple[MeteorService, Head], fake) -> None:  # noqa: F811
    s, head = svc
    s.configure_auto_spit(enabled=True, interval_s=10.0, count=50)
    _printing(s, spit_interval_s=0.0)  # the idle setting never fires in a print (interlayer off)
    head.pos, head.still = 5.5, True
    assert s.auto_spit_tick(0.0) is None and s.auto_spit_tick(100.0) is None
    assert "print" in s.auto_spit_state()["waiting"]
    assert spits(fake) == []


def test_auto_spit_rejects_out_of_range_settings(svc: tuple[MeteorService, Head]) -> None:  # noqa: F811
    s, _ = svc
    with pytest.raises(ValueError):
        s.configure_auto_spit(enabled=True, interval_s=1.0, count=50)  # min 5 s
    with pytest.raises(ValueError):
        s.configure_auto_spit(enabled=True, interval_s=30.0, count=0)
    assert s.auto_spit_state()["enabled"] is False


# ------------------------------------------------------------------ saved setting + API
def test_auto_spit_setting_is_saved_and_restored(svc: tuple[MeteorService, Head], tmp_path) -> None:  # noqa: F811
    s, _ = svc
    path = tmp_path / ".meteor_auto_spit.json"
    s.load_auto_spit(path)
    s.configure_auto_spit(enabled=True, interval_s=45.0, count=120)
    assert path.exists()
    s2 = MeteorService(s.client, snapshot_fn=Head().snapshot, plan_fn=lambda: None,  # type: ignore[arg-type]
                       job_fn=lambda: None)
    s2.load_auto_spit(path)
    st = s2.auto_spit_state()
    assert (st["enabled"], st["interval_s"], st["count"]) == (True, 45.0, 120)


def test_api_auto_spit_get_and_put(tmp_path, fake) -> None:  # noqa: F811
    from fastapi.testclient import TestClient

    from vention_printer_interface.api.app import create_app
    from vention_printer_interface.meteor_remote import MeteorClient

    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05,
                     meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port,
                                                default_timeout=3))
    with TestClient(app) as c:
        assert c.get("/api/meteor/auto-spit").json()["enabled"] is False
        r = c.put("/api/meteor/auto-spit", json={"enabled": True, "interval_s": 20, "count": 80})
        assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["count"] == 80
        assert c.put("/api/meteor/auto-spit",
                     json={"enabled": True, "interval_s": 1, "count": 80}).status_code == 422
        assert (tmp_path / ".meteor_auto_spit.json").exists()


# ------------------------------------------------------------- interlayer spits during a print
# Lab 2026-12-15 (Matt): the nozzles dry up between layers; parked, they stay wet with 1500 spits
# every 2-3 s — so every layer change keeps spitting at that rate until the next page is armed.
def _printing(s: MeteorService, **kw) -> None:  # noqa: ANN003
    from vention_printer_interface.control.print_settings import PrintSettings
    plan = PrintSettings(**{"meteor_control": True, "spit_count": 1500, "purge_position_mm": 5.0,
                            **kw})
    s._plan_fn = lambda: plan  # type: ignore[method-assign]
    s.print_active_fn = lambda: True


def test_interlayer_spits_every_interval_while_parked_over_the_spittoon(
    svc: tuple[MeteorService, Head], fake  # noqa: F811
) -> None:
    s, head = svc
    _printing(s, spit_interval_s=2.5)
    head.pos, head.still = 5.5, True
    assert s.auto_spit_tick(0.0) is not None
    assert s.auto_spit_tick(1.0) is None  # not due yet
    assert s.auto_spit_tick(2.5) is not None
    head.pos = 450.0  # jetting over the bed: never
    assert s.auto_spit_tick(10.0) is None
    head.pos = 5.5
    s.page_armed = True  # between "trigger page" and the page confirmed: never
    assert s.auto_spit_tick(20.0) is None
    s.page_armed = False
    assert s.auto_spit_tick(21.0) is not None
    assert spits(fake) == [1500, 1500, 1500]


def test_interlayer_spits_off_with_interval_zero_or_without_meteor_control(
    svc: tuple[MeteorService, Head], fake  # noqa: F811
) -> None:
    s, head = svc
    head.pos, head.still = 5.5, True
    _printing(s, spit_interval_s=0.0)
    assert s.auto_spit_tick(0.0) is None and s.auto_spit_tick(100.0) is None
    _printing(s, spit_interval_s=2.5, interlayer_spit_count=0)
    assert s.auto_spit_tick(200.0) is None
    assert spits(fake) == []


def test_auto_spit_waits_until_the_printhead_is_homed_after_a_power_cycle(
    svc: tuple[MeteorService, Head], fake  # noqa: F811
) -> None:
    """Lab 2026-12-17: the MachineMotion was off overnight with auto-spit on. At power-on the
    incremental drives read ~0 (= the spittoon) while the head sat at 250 mm, and auto-spit fired.
    An unhomed position is not a position: nothing over-the-spittoon may fire until it's homed."""
    s, head = svc
    s.configure_auto_spit(enabled=True, interval_s=10.0, count=50)
    head.pos, head.still, head.referenced = 5.5, True, False  # READS as the spittoon, not homed
    assert s.auto_spit_tick(0.0) is None
    assert "homed" in s.auto_spit_state()["waiting"]
    with pytest.raises(SpitInterlockError, match="homed"):
        s.spit(50, "manual")
    assert spits(fake) == []
    head.referenced = True  # homed: the reading is real now
    assert s.auto_spit_tick(1.0) is not None
    assert spits(fake) == [50]


def test_jet_anywhere_still_fires_on_an_unhomed_printhead(
    svc: tuple[MeteorService, Head], fake  # noqa: F811
) -> None:
    # The Jet & clean window jets wherever the head is stopped; homing doesn't matter there.
    s, head = svc
    head.pos, head.still, head.referenced = 0.0, True, False
    assert s.spit(30, "jet window", anywhere=True).count == 30
    assert spits(fake) == [30]


def test_clean_anywhere_and_the_head_readout_work_on_an_unhomed_printhead(
    svc: tuple[MeteorService, Head], fake  # noqa: F811
) -> None:
    s, head = svc
    head.pos, head.still, head.referenced = 5.5, True, False
    tel = s.telemetry()
    assert tel["printhead_mm"] == 5.5  # still shown (the Jet & clean window needs it)...
    assert tel["at_spittoon"] is False  # ...but never claimed to be over the spittoon
    with pytest.raises(SpitInterlockError, match="homed"):
        s.start_clean(0.2, 1000)  # a normal clean needs a homed head over the spittoon
    st = s.start_clean(0.2, 1000, anywhere=True)
    assert st["state"] in ("running", "done")
