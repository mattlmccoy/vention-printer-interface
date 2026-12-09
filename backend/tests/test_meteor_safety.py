"""Head mute (force white) and E-STOP stopping the printheads."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.meteor_safety import MeteorSafety, part_bits
from vention_printer_interface.meteor_remote import MeteorClient, Sig


class FakeClient:
    def __init__(self, fail: set[str] | None = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.fail = fail or set()

    def force_white(self, on: bool, pcc: int = 1, hdc: int = 1, rows_mask: int = 0) -> dict:
        self.calls.append(("white", on, pcc, hdc, rows_mask))
        if "white" in self.fail:
            raise OSError("PCC not answering")
        return {}

    def head_power(self, on: bool, pcc: int = 1, hdc: int = 0) -> dict:
        self.calls.append(("power", on, pcc, hdc))
        if "power" in self.fail:
            raise OSError("PCC not answering")
        return {}


def make(tmp: Path, client: FakeClient, heads: list[tuple[int, int, int]] | None = None,
         aborted: list[bool] | None = None) -> MeteorSafety:
    ab = aborted if aborted is not None else []
    return MeteorSafety(client, connect_fn=lambda: None, heads_fn=lambda: heads,
                        abort_fn=lambda: ab.append(True), settings_path=tmp / ".meteor_safety.json")


# ------------------------------------------------------------------------------------- muting
def test_row_bits_follow_the_hdc_2h2001_layout() -> None:
    assert part_bits(1, "rows12") == 0b0001 and part_bits(1, "rows34") == 0b0010
    assert part_bits(1, "all") == 0b0011
    assert part_bits(2, "rows12") == 0b0100 and part_bits(2, "all") == 0b1100
    with pytest.raises(ValueError):
        part_bits(1, "rows56")


def test_mute_and_unmute_parts(tmp_path: Path) -> None:
    c = FakeClient()
    s = make(tmp_path, c, heads=[(1, 1, 1)])
    s.set_mute(1, 1, 1, "rows34", True)
    assert c.calls[-1] == ("white", True, 1, 1, 0b0010)
    s.set_mute(1, 1, 1, "rows12", True)
    assert s.muted == {(1, 1): 0b0011}
    s.set_mute(1, 1, 1, "rows34", False)
    assert c.calls[-1] == ("white", False, 1, 1, 0b0010)
    assert s.muted == {(1, 1): 0b0001}
    snap = s.snapshot()["muted"]
    assert snap == [{"pcc": 1, "hdc": 1, "whole_board": False, "parts": [
        {"head": 1, "part": "rows12"}]}]


def test_unmute_all_clears_everything_it_set(tmp_path: Path) -> None:
    c = FakeClient()
    s = make(tmp_path, c, heads=[(1, 1, 1)])
    s.set_mute(1, 1, 1, "all", True)
    c.calls.clear()
    s.unmute_all()
    assert c.calls == [("white", False, 1, 1, 0b0011)]
    assert s.muted == {}


def test_a_failed_mute_keeps_the_old_state(tmp_path: Path) -> None:
    c = FakeClient(fail={"white"})
    s = make(tmp_path, c, heads=[(1, 1, 1)])
    with pytest.raises(OSError):
        s.set_mute(1, 1, 1, "rows12", True)
    assert s.muted == {}


# -------------------------------------------------------------------------------------- e-stop
def test_estop_does_nothing_to_the_heads_unless_enabled(tmp_path: Path) -> None:
    c = FakeClient()
    s = make(tmp_path, c, heads=[(1, 1, 1)])
    res = s.on_estop()
    assert res["skipped"] and c.calls == []


def test_estop_blanks_aborts_and_powers_off(tmp_path: Path) -> None:
    c, aborted = FakeClient(), []
    s = make(tmp_path, c, heads=[(1, 1, 1), (1, 2, 1)], aborted=aborted)
    s.set_settings(estop_stops_head=True)
    res = s.on_estop()
    assert c.calls[:2] == [("white", True, 1, 1, 0), ("white", True, 1, 2, 0)]  # whole boards
    assert aborted == [True]
    assert c.calls[-1] == ("power", False, 1, 0)
    assert [st["step"] for st in res["steps"]] == ["blank heads", "abort Meteor job",
                                                   "head power off"]
    assert all(st["ok"] for st in res["steps"])
    assert s.snapshot()["muted"][0]["whole_board"] is True  # shown as muted until cleared
    c.calls.clear()
    s.unmute_all()
    assert ("white", False, 1, 1, 0) in c.calls and ("white", False, 1, 2, 0) in c.calls


def test_estop_keeps_going_when_a_step_fails(tmp_path: Path) -> None:
    c, aborted = FakeClient(fail={"white"}), []
    s = make(tmp_path, c, heads=None, aborted=aborted)  # heads not discovered: board 1:1
    s.set_settings(estop_stops_head=True)
    res = s.on_estop()
    steps = {st["step"]: st for st in res["steps"]}
    assert not steps["blank heads"]["ok"] and "PCC not answering" in steps["blank heads"]["error"]
    assert aborted == [True] and steps["head power off"]["ok"]
    assert ("white", True, 1, 1, 0) in c.calls


def test_setting_persists(tmp_path: Path) -> None:
    s = make(tmp_path, FakeClient())
    s.set_settings(estop_stops_head=True)
    assert make(tmp_path, FakeClient()).settings.estop_stops_head is True


# ------------------------------------------------------------------------------ through the API
@pytest.fixture()
def fake() -> FakeMetPrint:
    return FakeMetPrint()


@pytest.fixture()
def api(tmp_path: Path, fake: FakeMetPrint) -> Iterator[TestClient]:
    app = create_app(
        backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
        meteor_client=MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3),
    )
    with TestClient(app) as c:
        yield c


def white_signals(fake: FakeMetPrint) -> list[tuple[int, int, int, int]]:
    """(state, pcc, hdc, xaddr) of every FORCEWHITE the fake MetPrint received."""
    out = []
    for m in fake.received:
        if m["cmd"] == "SetSignalReq" and m["signalid"] & 0xFF == Sig.FORCEWHITE:
            sid = m["signalid"]
            out.append((m["signalstate"], (sid >> 16) & 0xFF, (sid >> 8) & 0xFF, sid >> 24))
    return out


def test_mute_route_sends_force_white(api: TestClient, fake: FakeMetPrint) -> None:
    r = api.post("/api/meteor/mute", json={"pcc": 1, "hdc": 1, "head": 1, "part": "rows34",
                                           "on": True})
    assert r.status_code == 200, r.text
    assert white_signals(fake) == [(1, 1, 1, 0b0010)]
    assert r.json()["muted"][0]["parts"] == [{"head": 1, "part": "rows34"}]
    assert api.post("/api/meteor/unmute-all").status_code == 200
    assert white_signals(fake)[-1] == (0, 1, 1, 0b0010)


def test_estop_also_stops_the_heads_when_enabled(api: TestClient, fake: FakeMetPrint) -> None:
    assert api.put("/api/meteor/safety", json={"estop_stops_head": True}).status_code == 200
    api.post("/api/estop")  # no controller connected: the gantry part reports failure (502)
    end = time.monotonic() + 5
    while time.monotonic() < end and not api.get("/api/meteor/safety").json().get("last_estop"):
        time.sleep(0.05)
    last = api.get("/api/meteor/safety").json()["last_estop"]
    assert last and [s["step"] for s in last["steps"]][0] == "blank heads"
    assert (1, 1, 1, 0) in white_signals(fake)
    power = [m for m in fake.received
             if m["cmd"] == "SetSignalReq" and m["signalid"] & 0xFF == Sig.HDPOWER]
    assert power and power[-1]["signalstate"] == 0
