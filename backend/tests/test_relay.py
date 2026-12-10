"""vpi-serve --relay: this computer's operator forwards everything to the lab PC's remote access."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from vention_printer_interface.api.remote_routes import build_remote_router
from vention_printer_interface.relay import LabLink, create_relay_app, read_link_url
from vention_printer_interface.remote_access import (
    RemoteAccess,
    RemoteGate,
    set_passcode,
    write_link_file,
)

PASS = "binder-jet-42"


def fake_lab(tmp: Path) -> tuple[FastAPI, RemoteAccess]:
    """A lab operator: the real passcode gate and login route, plus a few routes to forward."""
    ra = RemoteAccess(tmp, 8020)
    set_passcode(ra.cfg, PASS)
    app = FastAPI()
    app.include_router(build_remote_router(ra, lambda *a: None))

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"version": "lab"}

    @app.post("/api/echo")
    async def echo(body: dict[str, Any]) -> JSONResponse:
        return JSONResponse({"got": body}, headers={"x-lab": "1"})

    @app.get("/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(iter([b"a", b"b", b"c"]), media_type="text/plain")

    @app.websocket("/ws/telemetry")
    async def ws(sock: WebSocket) -> None:
        await sock.accept()
        await sock.send_json({"tick": 1})
        msg = await sock.receive_text()
        await sock.send_text(f"echo:{msg}")
        await sock.close()

    app.add_middleware(RemoteGate, cfg_fn=lambda: ra.cfg)
    return app, ra


def link_file(tmp: Path, url: str | None) -> Path:
    return write_link_file(tmp, url)


# --------------------------------------------------------------------------------- link file
def test_reads_the_current_address_from_the_link_file(tmp_path: Path) -> None:
    p = link_file(tmp_path, "https://quiet-river.trycloudflare.com")
    assert read_link_url(p) == "https://quiet-river.trycloudflare.com"
    link_file(tmp_path, None)  # remote access turned off on the lab PC
    assert read_link_url(p) is None
    assert read_link_url(tmp_path / "missing.html") is None


# ------------------------------------------------------------------------------ http relaying
@pytest.fixture
def relay(tmp_path: Path) -> Iterator[tuple[TestClient, LabLink, Path]]:
    lab, _ = fake_lab(tmp_path / "lab")
    lp = link_file(tmp_path, "https://lab-one.trycloudflare.com")
    transport = httpx.ASGITransport(app=lab)
    link = LabLink(lp, PASS, transport=transport)
    with TestClient(create_relay_app(link)) as c:
        yield c, link, lp


def test_relays_requests_after_logging_in(relay: tuple[TestClient, LabLink, Path]) -> None:
    c, link, _ = relay
    r = c.get("/api/health")
    assert r.status_code == 200 and r.json() == {"version": "lab"}
    assert link.logged_in
    r = c.post("/api/echo", json={"a": 1}, headers={"x-vpi-client": "1"})
    assert r.json() == {"got": {"a": 1}} and r.headers["x-lab"] == "1"
    assert c.get("/stream").text == "abc"
    assert "set-cookie" not in r.headers  # the relay keeps the lab session to itself


def test_logs_in_again_when_the_session_ends(relay: tuple[TestClient, LabLink, Path]) -> None:
    c, link, _ = relay
    assert c.get("/api/health").status_code == 200
    link.token = "999.bogus"  # e.g. the passcode was changed on the lab PC
    assert c.get("/api/health").status_code == 200


def test_wrong_passcode_is_reported(tmp_path: Path) -> None:
    lab, _ = fake_lab(tmp_path / "lab")
    lp = link_file(tmp_path, "https://lab-one.trycloudflare.com")
    link = LabLink(lp, "not-the-passcode", transport=httpx.ASGITransport(app=lab))
    with TestClient(create_relay_app(link)) as c:
        r = c.get("/api/health")
        assert r.status_code == 502 and "passcode" in r.json()["detail"]
        st = c.get("/relay/status").json()
        assert st["url"] == "https://lab-one.trycloudflare.com" and st["logged_in"] is False


def test_lab_off_says_so(tmp_path: Path) -> None:
    lp = link_file(tmp_path, None)
    with TestClient(create_relay_app(LabLink(lp, PASS))) as c:
        r = c.get("/api/health")
        assert r.status_code == 503 and "remote access is off" in r.json()["detail"]


def test_follows_a_new_address(tmp_path: Path) -> None:
    lab, _ = fake_lab(tmp_path / "lab")
    lp = link_file(tmp_path, "https://lab-one.trycloudflare.com")
    seen: list[str] = []
    asgi = httpx.ASGITransport(app=lab)

    class Spy(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            seen.append(request.url.host)
            if request.url.host == "lab-one.trycloudflare.com" and len(seen) > 2:
                raise httpx.ConnectError("old tunnel is gone")
            return await asgi.handle_async_request(request)

    link = LabLink(lp, PASS, transport=Spy())
    with TestClient(create_relay_app(link)) as c:
        assert c.get("/api/health").status_code == 200  # login + request on lab-one
        link_file(tmp_path, "https://lab-two.trycloudflare.com")  # lab restarted
        assert c.get("/api/health").status_code == 200
        assert link.url == "https://lab-two.trycloudflare.com"
    assert "lab-two.trycloudflare.com" in seen


# --------------------------------------------------------------------------------- websockets
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def live_lab(tmp_path: Path) -> Iterator[str]:
    lab, _ = fake_lab(tmp_path / "lab")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(lab, host="127.0.0.1", port=port, log_level="error",
                                           lifespan="off"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    end = time.monotonic() + 5
    while not server.started and time.monotonic() < end:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)


def test_relays_websockets(tmp_path: Path, live_lab: str) -> None:
    lp = link_file(tmp_path, live_lab)
    with TestClient(create_relay_app(LabLink(lp, PASS))) as c:
        with c.websocket_connect("/ws/telemetry") as ws:
            assert ws.receive_json() == {"tick": 1}
            ws.send_text("hi")
            assert ws.receive_text() == "echo:hi"


def test_event_loop_is_not_blocked(tmp_path: Path) -> None:
    # read_link_url is cheap and sync; make sure LabLink works from a fresh loop too.
    lp = link_file(tmp_path, "https://x.trycloudflare.com")
    link = LabLink(lp, PASS)
    assert asyncio.run(link.current_url()) == "https://x.trycloudflare.com"


# ------------------------------------------------------------------------------------- vpi-serve
def test_passcode_is_saved_privately_and_env_wins(tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    from vention_printer_interface.api import server

    monkeypatch.setattr(server.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("VPI_REMOTE_PASSCODE", raising=False)
    assert server.load_passcode() is None
    server.save_passcode("  abcd-efgh-jkmn-pqrs\n")
    assert server.load_passcode() == "abcd-efgh-jkmn-pqrs"
    monkeypatch.setenv("VPI_REMOTE_PASSCODE", "from-env-1234")
    assert server.load_passcode() == "from-env-1234"


def test_relay_without_a_passcode_stops_with_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from vention_printer_interface.api import server

    monkeypatch.setattr(server.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("VPI_REMOTE_PASSCODE", raising=False)
    with pytest.raises(SystemExit):
        server.main(["--relay", str(tmp_path / "VPI remote link.html")])
    assert "--save-passcode" in capsys.readouterr().err


def test_asks_the_lab_for_the_clients_own_encoding(tmp_path: Path) -> None:
    lab, _ = fake_lab(tmp_path / "lab")
    lp = link_file(tmp_path, "https://lab-one.trycloudflare.com")
    asked: list[str | None] = []
    asgi = httpx.ASGITransport(app=lab)

    class Spy(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/health":
                asked.append(request.headers.get("accept-encoding"))
            return await asgi.handle_async_request(request)

    with TestClient(create_relay_app(LabLink(lp, PASS, transport=Spy()))) as c:
        c.get("/api/health", headers={"accept-encoding": "identity"})
        c.get("/api/health", headers={"accept-encoding": "gzip"})
    assert asked == ["identity", "gzip"]


def test_status_reports_this_computers_own_version_and_os(tmp_path: Path) -> None:
    """The console's update banner must tell the relay apart from the lab PC: /api/health is the
    lab's (forwarded), /relay/status is this computer's."""
    import platform

    from vention_printer_interface import __version__

    lab, _ = fake_lab(tmp_path / "lab")
    link = LabLink(link_file(tmp_path, "https://lab-one.trycloudflare.com"), PASS,
                   transport=httpx.ASGITransport(app=lab))
    with TestClient(create_relay_app(link)) as c:
        st = c.get("/relay/status").json()
    assert st["relay"] is True
    assert st["version"] == __version__ and st["platform"] == platform.platform()
    from vention_printer_interface.build_info import operator_build
    assert st["build"] == operator_build()  # the console badge compares commits


def test_status_is_readable_by_the_hosted_console_only(tmp_path: Path) -> None:
    lab, _ = fake_lab(tmp_path / "lab")
    link = LabLink(link_file(tmp_path, "https://lab-one.trycloudflare.com"), PASS,
                   transport=httpx.ASGITransport(app=lab))
    site = "https://mattlmccoy.github.io"
    with TestClient(create_relay_app(link, site_origin=site)) as c:
        ok = c.get("/relay/status", headers={"origin": site})
        local = c.get("/relay/status", headers={"origin": "http://localhost:5173"})
        other = c.get("/relay/status", headers={"origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == site
    assert local.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in other.headers
