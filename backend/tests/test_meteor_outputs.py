"""Meteor's spare GPIO outputs: names, manual switching and rules (on while printing / cleaning)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.meteor_outputs import MeteorOutputs
from vention_printer_interface.meteor_remote import MeteorClient, Sig


class FakeClient:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[int, bool]] = []
        self.fail = fail

    def set_output(self, output: int, state: bool, pcc: int = 1,
                   hdc: int = 0) -> dict[str, Any]:
        if self.fail:
            raise OSError("PCC not answering")
        self.calls.append((output, state))
        return {}


def make(tmp: Path, client: FakeClient, printing: list[bool], cleaning: list[bool]
         ) -> MeteorOutputs:
    return MeteorOutputs(client, connect_fn=lambda: None, print_running_fn=lambda: printing[0],
                         cleaning_fn=lambda: cleaning[0],
                         settings_path=tmp / ".meteor_outputs.json")


def test_defaults_are_manual_and_untouched(tmp_path: Path) -> None:
    c = FakeClient()
    o = make(tmp_path, c, [True], [True])
    o.tick()
    assert c.calls == []  # nothing switches until someone sets a rule or a switch
    snap = o.snapshot()["outputs"]
    assert [x["output"] for x in snap] == [1, 2, 3, 4]
    assert all(x["rule"] == "manual" and x["state"] is None for x in snap)


def test_manual_switching(tmp_path: Path) -> None:
    c = FakeClient()
    o = make(tmp_path, c, [False], [False])
    o.set_manual(2, True)
    o.set_manual(2, False)
    assert c.calls == [(2, True), (2, False)]
    assert o.snapshot()["outputs"][1]["state"] is False


def test_rule_outputs_follow_printing_and_cleaning(tmp_path: Path) -> None:
    c, printing, cleaning = FakeClient(), [False], [False]
    o = make(tmp_path, c, printing, cleaning)
    o.configure(1, name="binder pump", rule="printing")
    o.configure(3, name="spittoon vacuum", rule="cleaning")
    o.tick()
    assert c.calls == [(1, False), (3, False)]  # brought to the rule's state once
    c.calls.clear()
    o.tick()
    assert c.calls == []  # only changes are sent
    printing[0] = True
    o.tick()
    assert c.calls == [(1, True)]
    cleaning[0] = True
    printing[0] = False
    o.tick()
    assert c.calls[-2:] == [(1, False), (3, True)]
    with pytest.raises(RuntimeError, match="rule"):
        o.set_manual(1, True)  # a rule owns it


def test_names_and_rules_persist(tmp_path: Path) -> None:
    o = make(tmp_path, FakeClient(), [False], [False])
    o.configure(4, name="lights", rule="printing")
    again = make(tmp_path, FakeClient(), [False], [False])
    assert again.snapshot()["outputs"][3] | {"state": None} == {
        "output": 4, "name": "lights", "rule": "printing", "state": None, "changed_at": None}


def test_bad_rule_or_output(tmp_path: Path) -> None:
    o = make(tmp_path, FakeClient(), [False], [False])
    with pytest.raises(ValueError):
        o.configure(1, name="x", rule="always")
    with pytest.raises(ValueError):
        o.configure(5, name="x", rule="manual")


def test_errors_are_recorded_not_raised_by_the_rule_loop(tmp_path: Path) -> None:
    o = make(tmp_path, FakeClient(fail=True), [True], [False])
    o.configure(1, name="pump", rule="printing")
    o.tick()
    snap = o.snapshot()
    assert "PCC not answering" in (snap["last_error"] or "") and snap["outputs"][0]["state"] is None


def test_stop_turns_rule_outputs_off(tmp_path: Path) -> None:
    c, printing = FakeClient(), [True]
    o = make(tmp_path, c, printing, [False])
    o.configure(1, name="pump", rule="printing")
    o.set_manual(2, True)
    o.tick()
    c.calls.clear()
    o.stop()
    assert c.calls == [(1, False)]  # the rule output goes off; the manual one is left alone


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


def test_api_outputs(api: TestClient, fake: FakeMetPrint) -> None:
    r = api.put("/api/meteor/outputs/2", json={"name": "lights", "rule": "manual"})
    assert r.status_code == 200 and r.json()["outputs"][1]["name"] == "lights"
    assert api.post("/api/meteor/outputs/2/set", json={"on": True}).status_code == 200
    sigs = [(m["signalid"] & 0xFF, m["signalstate"], (m["signalid"] >> 8) & 0xFF)
            for m in fake.received if m["cmd"] == "SetSignalReq"]
    assert (Sig.OUT2, 1, 0) in sigs  # PCC output (hdc 0)
    assert api.put("/api/meteor/outputs/2", json={"name": "x", "rule": "nope"}).status_code == 400
    assert api.get("/api/meteor/outputs").json()["outputs"][1]["state"] is True
