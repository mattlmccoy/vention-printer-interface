"""Remote access: passcode, session cookies, the tunnel gate and the cloudflared manager."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from vention_printer_interface.api.app import create_app
from vention_printer_interface.remote_access import (
    COOKIE,
    LINK_FILE,
    LoginLimiter,
    RemoteAccess,
    RemoteConfig,
    check_passcode,
    is_tunnel_request,
    make_session,
    safe_next,
    session_ok,
    set_passcode,
)

TUNNEL = {"cf-connecting-ip": "203.0.113.9", "host": "abc-def.trycloudflare.com"}
PASS = "binder-jet-42"


class FakeProc:
    """Stands in for cloudflared: prints its banner lines, then runs until terminated."""

    def __init__(self, lines: list[str]) -> None:
        self._done = threading.Event()
        self.returncode: int | None = None
        self.stdout = self._gen(lines)

    def _gen(self, lines: list[str]) -> Iterator[str]:
        yield from (line + "\n" for line in lines)
        self._done.wait(5)

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0
        self._done.set()

    kill = terminate

    def wait(self, timeout: float | None = None) -> int:
        self._done.wait(timeout)
        return self.returncode or 0


def fake_popen(url: str = "https://quiet-river-lab.trycloudflare.com") -> Any:
    calls: list[list[str]] = []

    def popen(cmd: list[str], **_: Any) -> FakeProc:
        calls.append(cmd)
        return FakeProc([
            "INF Requesting new quick Tunnel on trycloudflare.com...",
            f"INF |  {url}  |",
            "INF Registered tunnel connection connIndex=0",
        ])

    popen.calls = calls  # type: ignore[attr-defined]
    return popen


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RemoteAccess:
    exe = tmp_path / "cloudflared.exe"
    exe.write_text("")
    ra = RemoteAccess(tmp_path, 8020, popen=fake_popen())
    ra.cfg.cloudflared = str(exe)
    return ra


@pytest.fixture
def client(tmp_path: Path, remote: RemoteAccess) -> Iterator[TestClient]:
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05,
                     remote_access=remote)
    with TestClient(app) as c:
        yield c


def wait_for(pred: Any, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met")


# ------------------------------------------------------------------------------- pure functions
def test_passcode_hash_roundtrip_and_minimum_length() -> None:
    cfg = RemoteConfig()
    assert not check_passcode(cfg, "anything")
    with pytest.raises(ValueError):
        set_passcode(cfg, "short")
    set_passcode(cfg, PASS)
    assert check_passcode(cfg, PASS) and not check_passcode(cfg, PASS + "x")
    assert PASS not in (cfg.passcode_hash or "")


def test_session_cookie_expires_and_dies_with_a_new_passcode() -> None:
    cfg = RemoteConfig()
    set_passcode(cfg, PASS)
    tok = make_session(cfg, now=1000.0)
    assert session_ok(cfg, tok, now=1001.0)
    assert not session_ok(cfg, tok, now=1000.0 + 31 * 86400)  # past 30 days
    assert not session_ok(cfg, tok[:-2] + "xx", now=1001.0)
    assert not session_ok(cfg, None) and not session_ok(cfg, "garbage")
    set_passcode(cfg, "another-passcode")
    assert not session_ok(cfg, tok, now=1001.0)


def test_tunnel_requests_are_recognised() -> None:
    assert is_tunnel_request({"cf-connecting-ip": "1.2.3.4", "host": "127.0.0.1:8020"})
    assert is_tunnel_request({"host": "word-word.trycloudflare.com"})
    assert not is_tunnel_request({"host": "127.0.0.1:8020"})
    assert not is_tunnel_request({"host": "localhost"})


def test_safe_next_keeps_redirects_on_site() -> None:
    assert safe_next("next=%2Fsettings%3Fa%3D1") == "/settings?a=1"
    assert safe_next("next=https%3A%2F%2Fevil.example") == "/"
    assert safe_next("next=%2F%2Fevil.example") == "/"
    assert safe_next("") == "/"


def test_login_limiter_locks_after_five_failures() -> None:
    now = [0.0]
    lim = LoginLimiter(clock=lambda: now[0])
    for _ in range(5):
        assert lim.locked_for("ip") == 0
        lim.failed("ip")
    assert lim.locked_for("ip") > 0
    now[0] = 61.0
    assert lim.locked_for("ip") == 0


# ------------------------------------------------------------------------------------- the gate
def test_local_requests_never_see_the_gate(client: TestClient) -> None:
    assert client.get("/api/health").status_code == 200


def test_tunnel_requests_need_a_login(client: TestClient) -> None:
    r = client.get("/api/health", headers=TUNNEL)
    assert r.status_code == 401
    r = client.get("/settings?x=1", headers=TUNNEL, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/remote-login?next=")
    page = client.get("/remote-login?next=%2Fsettings", headers=TUNNEL)
    assert page.status_code == 200 and "Passcode" in page.text and '"/settings"' in page.text


def test_login_without_a_passcode_set_is_refused(client: TestClient) -> None:
    r = client.post("/api/remote/login", json={"passcode": PASS}, headers=TUNNEL)
    assert r.status_code == 401


def test_login_then_everything_works(client: TestClient, remote: RemoteAccess) -> None:
    assert client.put("/api/remote/config", json={"passcode": PASS}).status_code == 200
    assert client.post("/api/remote/login", json={"passcode": "wrong-one!"},
                       headers=TUNNEL).status_code == 401
    r = client.post("/api/remote/login", json={"passcode": PASS}, headers=TUNNEL)
    assert r.status_code == 200
    tok = r.cookies.get(COOKIE)
    assert tok and session_ok(remote.cfg, tok)
    assert "secure" in r.headers["set-cookie"].lower()
    assert client.get("/api/health", headers={**TUNNEL, "cookie": f"{COOKIE}={tok}"}
                      ).status_code == 200


def test_wrong_passcodes_lock_the_address(client: TestClient) -> None:
    client.put("/api/remote/config", json={"passcode": PASS})
    for _ in range(5):
        client.post("/api/remote/login", json={"passcode": "nope-nope"}, headers=TUNNEL)
    r = client.post("/api/remote/login", json={"passcode": PASS}, headers=TUNNEL)
    assert r.status_code == 429


def test_websocket_through_the_tunnel_needs_a_session(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/telemetry", headers=TUNNEL) as ws:
            ws.receive_json()
    assert exc.value.code == 4401
    with client.websocket_connect("/ws/telemetry") as ws:  # local: fine
        assert isinstance(ws.receive_json(), dict)


def test_remote_visitors_cannot_change_settings_or_the_tunnel(client: TestClient) -> None:
    client.put("/api/remote/config", json={"passcode": PASS})
    tok = client.post("/api/remote/login", json={"passcode": PASS},
                      headers=TUNNEL).cookies.get(COOKIE)
    h = {**TUNNEL, "cookie": f"{COOKIE}={tok}"}
    assert client.put("/api/remote/config", json={"passcode": "taken-over!"},
                      headers=h).status_code == 403
    assert client.post("/api/remote/stop", headers=h).status_code == 403
    st = client.get("/api/remote/status", headers=h).json()
    assert st["via_tunnel"] is True


# ----------------------------------------------------------------------------------- the tunnel
def test_start_needs_a_passcode(client: TestClient) -> None:
    r = client.post("/api/remote/start")
    assert r.status_code == 409 and "passcode" in r.json()["detail"]


def test_start_finds_the_url_and_writes_the_link_file(
    client: TestClient, remote: RemoteAccess, tmp_path: Path
) -> None:
    client.put("/api/remote/config", json={"passcode": PASS})
    assert client.post("/api/remote/start").status_code == 200
    wait_for(lambda: remote.tunnel.state == "running")
    st = client.get("/api/remote/status").json()
    assert st["url"] == "https://quiet-river-lab.trycloudflare.com"
    cmd = remote.tunnel._popen.calls[0]  # type: ignore[attr-defined]
    assert cmd[-2:] == ["--url", "http://127.0.0.1:8020"]
    link = (tmp_path / LINK_FILE).read_text()
    assert "quiet-river-lab.trycloudflare.com" in link
    client.post("/api/remote/stop")
    assert remote.tunnel.state == "stopped"
    assert "off" in (tmp_path / LINK_FILE).read_text()


def test_autostart_on_boot(tmp_path: Path, remote: RemoteAccess) -> None:
    set_passcode(remote.cfg, PASS)
    remote.cfg.autostart = True
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05,
                     remote_access=remote)
    with TestClient(app):
        wait_for(lambda: remote.tunnel.url is not None)
    assert remote.tunnel.state == "stopped"  # stopped again on shutdown


def test_missing_cloudflared_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vention_printer_interface.remote_access.find_cloudflared",
                        lambda configured=None: None)
    ra = RemoteAccess(tmp_path, 8020, popen=fake_popen())
    set_passcode(ra.cfg, PASS)
    ra.start()
    st = ra.status()
    assert st["state"] == "error" and "not installed" in st["error"]
    assert st["install_hint"]


def test_config_persists_without_the_passcode(tmp_path: Path) -> None:
    ra = RemoteAccess(tmp_path, 8020)
    assert not (tmp_path / ".remote_access.json").exists()  # nothing written until a passcode
    set_passcode(ra.cfg, PASS)
    ra.save()
    text = (tmp_path / ".remote_access.json").read_text()
    assert PASS not in text
    again = RemoteAccess(tmp_path, 8020)
    assert check_passcode(again.cfg, PASS)



def test_shutdown_without_a_tunnel_leaves_the_link_file_alone(
    tmp_path: Path, remote: RemoteAccess
) -> None:
    # Lab 2026-12-15: a Mac operator that never ran a tunnel wrote "Remote access to the lab PC is
    # off" on shutdown; pointed at the shared folder, that would clobber the lab PC's live link.
    (tmp_path / LINK_FILE).write_text("the lab PC's live link")
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05,
                     remote_access=remote)
    with TestClient(app):
        pass
    assert (tmp_path / LINK_FILE).read_text() == "the lab PC's live link"
