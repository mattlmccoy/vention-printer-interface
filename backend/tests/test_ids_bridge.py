from pathlib import Path

from fastapi.testclient import TestClient

from vention_printer_interface.api.app import create_app
from vention_printer_interface.api.ids_bridge_routes import BridgeAck, IdsBridge

IDS = {"Origin": "https://mattlmccoy.github.io", "Host": "127.0.0.1:8020", "X-VPI-Client": "1"}


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_round_trip_status_command_ack() -> None:
    clock = Clock()
    b = IdsBridge(clock)
    assert b.status() == {"status": None, "age_s": None}
    assert b.exchange({"connection": "CONNECTED", "fluidC": 24.6}, []) == []
    clock.t += 1.5
    assert b.status() == {"status": {"connection": "CONNECTED", "fluidC": 24.6}, "age_s": 1.5}

    cid = b.queue("set_vacuum", 30)
    assert b.result(cid)["state"] == "queued"
    handed = b.exchange(None, [])
    assert handed == [{"id": cid, "command": "set_vacuum", "value": 30}]
    assert b.exchange(None, []) == []  # handed over once
    assert b.result(cid)["state"] == "sent"
    b.exchange(None, [BridgeAck(id=cid, ok=True, message="Vacuum_SETPOINT set to 30.")])
    done = b.result(cid)
    assert (done["state"], done["ok"]) == ("done", True)
    assert done["message"] == "Vacuum_SETPOINT set to 30."


def test_commands_expire_when_the_ids_screen_is_away() -> None:
    clock = Clock()
    b = IdsBridge(clock)
    cid = b.queue("run", None)
    clock.t += 11
    r = b.result(cid)
    assert r["state"] == "expired" and r["ok"] is False and "did not pick this up" in r["message"]
    assert b.exchange(None, []) == []  # never handed over late

    sent = b.queue("stop", None)
    b.exchange(None, [])
    clock.t += 21
    assert b.result(sent)["state"] == "expired"


def test_api_cross_origin_and_tunnel(tmp_path: Path) -> None:
    app = create_app(backend="none", experiments_root=tmp_path, site_origin="https://mattlmccoy.github.io")
    with TestClient(app) as c:
        # Chrome's preflight from the IDS GUI (github.io -> 127.0.0.1, Local Network Access).
        pre = c.options("/api/ids/bridge", headers={
            **IDS, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-vpi-client",
            "Access-Control-Request-Private-Network": "true",
        })
        assert pre.status_code == 200
        assert pre.headers["access-control-allow-origin"] == "https://mattlmccoy.github.io"
        assert pre.headers.get("access-control-allow-private-network") == "true"

        no_header = {"Origin": IDS["Origin"], "Host": IDS["Host"]}
        sim = {"status": {"connection": "SIMULATION"}}
        assert c.post("/api/ids/bridge", json=sim, headers=no_header).status_code == 403
        r = c.post("/api/ids/bridge", json={"status": {"connection": "SIMULATION"}}, headers=IDS)
        assert r.status_code == 200 and r.json() == {"commands": []}
        assert c.get("/api/ids/status").json()["status"] == {"connection": "SIMULATION"}

        cid = c.post("/api/ids/commands", json={"command": "set_flow", "value": 50}).json()["id"]
        assert c.post("/api/ids/bridge", json={}, headers=IDS).json()["commands"][0]["id"] == cid
        nack = {"acks": [{"id": cid, "ok": False, "message": "control is off"}]}
        c.post("/api/ids/bridge", json=nack, headers=IDS)
        assert c.get(f"/api/ids/commands/{cid}").json()["message"] == "control is off"
        assert c.get("/api/ids/commands/nope").status_code == 404
        assert c.post("/api/ids/commands", json={"command": "Run; rm"}).status_code == 422

        # A remote-access visitor never poses as the IDS (the passcode login refuses it first;
        # the bridge itself refuses even a logged-in visitor).
        tunnel = {**IDS, "cf-connecting-ip": "203.0.113.9"}
        r = c.post("/api/ids/bridge", json={"status": {}}, headers=tunnel)
        assert r.status_code in (401, 403)


def test_bridge_refuses_tunnel_even_without_the_login_guard() -> None:
    from fastapi import FastAPI

    from vention_printer_interface.api.ids_bridge_routes import build_ids_bridge_router

    app = FastAPI()
    app.include_router(build_ids_bridge_router(IdsBridge()))
    with TestClient(app) as c:
        assert c.post("/api/ids/bridge", json={}, headers={"cf-ray": "x"}).status_code == 403
        assert c.post("/api/ids/bridge", json={}).status_code == 200
