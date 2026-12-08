"""An operator on another PC driving the Meteor PC's MetPrint/MetIndustrial (e.g. a Mac).

MetPrint opens job files itself, so their paths must be the Meteor PC's; the Meteor cfg lives
on the Meteor PC; and the spit/tickle base frequency can't be read from it."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_meteor_remote import FakeMetPrint
from test_meteor_wiring import Head, signals

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.meteor_remote_adapter import (
    RemoteApiMeteorAdapter,
    map_job_path,
    parse_path_map,
)
from vention_printer_interface.control.meteor_service import MeteorService
from vention_printer_interface.control.print_settings import PrintSettings
from vention_printer_interface.meteor_remote import MeteorClient, MeteorError, Sig

MAC = "/Users/me/GaTech Dropbox"
WIN = r"C:\Users\me\GaTech Dropbox"
PAGE = MAC + "/research/Hot Folder/_archive/T/T_Page1_Clr1.tif"


def test_parse_path_map() -> None:
    assert parse_path_map(None) is None and parse_path_map("") is None
    assert parse_path_map(f"{MAC}={WIN}") == (MAC, WIN)
    with pytest.raises(ValueError, match="SRC=DST"):
        parse_path_map("/only/one/side")


def test_mac_path_maps_to_windows_backslashes() -> None:
    expected = WIN + r"\research\Hot Folder\_archive\T\T_Page1_Clr1.tif"
    assert map_job_path(PAGE, (MAC, WIN)) == expected
    assert map_job_path(PAGE, (MAC + "/", WIN + "\\")) == map_job_path(PAGE, (MAC, WIN))
    assert map_job_path(MAC, (MAC, WIN)) == WIN
    # a path outside SRC can't be translated (and a mere prefix of a folder name doesn't count)
    assert map_job_path("/Users/me/Elsewhere/x.tif", (MAC, WIN)) is None
    assert map_job_path(MAC + "2/x.tif", (MAC, WIN)) is None
    # Windows -> POSIX keeps forward slashes
    assert map_job_path(WIN + r"\a\b.tif", (WIN, "/mnt/dropbox")) == "/mnt/dropbox/a/b.tif"
    assert map_job_path(PAGE, None) == PAGE


def _adapter(host: str, path_map: tuple[str, str] | None = None) -> RemoteApiMeteorAdapter:
    return RemoteApiMeteorAdapter(MeteorClient(host, 1, 2), path_map=path_map)


def test_remote_meteor_refuses_a_path_it_cannot_open() -> None:
    with pytest.raises(MeteorError, match="--meteor-path-map"):
        _adapter("143.215.240.116").meteor_path(PAGE)
    assert _adapter("143.215.240.116", (MAC, WIN)).meteor_path(PAGE).startswith(WIN + "\\")
    # an operator on the Meteor PC, or a remote one already given a Windows path, is unchanged
    assert _adapter("localhost").meteor_path(PAGE) == PAGE
    win_page = WIN + r"\T_Page1_Clr1.tif"
    assert _adapter("143.215.240.116").meteor_path(win_page) == win_page
    with pytest.raises(MeteorError, match="not under"):
        _adapter("143.215.240.116", (MAC, WIN)).meteor_path("/tmp/T_Page1_Clr1.tif")


@pytest.fixture()
def fake() -> FakeMetPrint:
    return FakeMetPrint()


@pytest.fixture()
def svc(fake: FakeMetPrint) -> Iterator[MeteorService]:
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    s = MeteorService(client, snapshot_fn=Head().snapshot, plan_fn=_plan, job_fn=lambda: None)
    yield s
    client.close()


def _plan() -> PrintSettings:
    from test_meteor_wiring import meteor_plan
    return meteor_plan()


def test_unknown_base_frequency_is_adopted_not_restored(
    svc: MeteorService, fake: FakeMetPrint
) -> None:
    """No cfg to read the base frequency from: a spit or clean at a frequency leaves it set (there
    is nothing known to restore), and it becomes the base later spits return to."""
    assert svc.base_freq_hz is None
    svc.spit(200, "manual", freq_hz=5000)
    assert signals(fake) == [(Sig.SET_TICKLE_FREQ, 0, 0, 5000), (Sig.SPIT, 0, 0, 200)]
    assert svc.base_freq_hz == 5000
    svc.spit(100, "manual", freq_hz=7000)  # now there is a base: restored after
    assert signals(fake)[-3:] == [(Sig.SET_TICKLE_FREQ, 0, 0, 7000), (Sig.SPIT, 0, 0, 100),
                                  (Sig.SET_TICKLE_FREQ, 0, 0, 5000)]


def test_unknown_base_frequency_after_clean(svc: MeteorService, fake: FakeMetPrint) -> None:
    svc.start_clean(0.2, 1000)
    deadline = time.monotonic() + 5
    while (svc.clean_status() or {}).get("state") == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert svc.clean_status()["state"] == "done"  # type: ignore[index]
    assert signals(fake) == [(Sig.SET_TICKLE_FREQ, 0, 0, 1000), (Sig.SPIT, 0, 0, 200)]
    assert svc.base_freq_hz == 1000


@pytest.fixture()
def remote_api(tmp_path: Any, fake: FakeMetPrint) -> Iterator[TestClient]:
    """An operator whose Meteor client points at another host (the fake still answers locally,
    via a client whose host name is not a local one)."""
    client = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3)
    client.connect()
    client.host = "lab-pc"  # connected already; from here it reports itself as a remote host
    app = create_app(backend="none", experiments_root=tmp_path, jobs_roots=[tmp_path / "jobs"],
                     meteor_client=client)
    with TestClient(app) as c:
        yield c
    client.close()


def test_remote_operator_points_to_the_meteor_pc_for_the_cfg(remote_api: TestClient) -> None:
    r = remote_api.get("/api/meteor/config")
    assert r.status_code == 404 and "lab-pc" in r.json()["detail"]
    assert remote_api.get("/api/meteor/telemetry").json()["local"] is False
