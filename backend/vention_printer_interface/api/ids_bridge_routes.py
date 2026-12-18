"""IDS bridge: the ink delivery system GUI and this console, via this operator (Matt 2026-12-17).

The IDS GUI runs on https://mattlmccoy.github.io/ids-gui/ and owns the IDS controller over Web
Serial; this console runs on the operator (http://127.0.0.1:8020). Different origins, so the
browser tabs cannot talk to each other directly. The IDS tab posts here instead, about once a
second, and picks up any commands queued by the console in the reply.

- POST /api/ids/bridge          IDS GUI: latest status + acks for commands it finished;
                                replies with the commands waiting for it. Local only.
- GET  /api/ids/status          console: the latest status and its age (server clock)
- POST /api/ids/commands        console: queue a command; replies with its id
- GET  /api/ids/commands/{id}   console: queued | sent | done (ok, message) | expired

The IDS GUI still decides: it runs a command only while its operator has switched on "Allow
printer console control", and validates every value itself (ids-gui/js/printer-link.js).
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from vention_printer_interface.remote_access import is_tunnel_request

# A command the IDS tab has not picked up by now is dropped: the console should not act later
# than the operator expects (the IDS tab was closed, frozen or not connected).
COMMAND_PICKUP_S = 10.0
# Sent but never acked (IDS tab closed mid-command).
COMMAND_ACK_S = 20.0
MAX_QUEUED = 20
MAX_KEPT = 100
PICKUP_MISSED = "The IDS screen did not pick this up. Is the IDS GUI open and connected?"
ACK_MISSED = "The IDS screen took it but never answered."


class BridgeAck(BaseModel):
    id: str = Field(..., max_length=64)
    ok: bool
    message: str = Field("", max_length=500)


class BridgeBody(BaseModel):
    status: dict[str, Any] | None = None
    acks: list[BridgeAck] = Field(default_factory=list, max_length=MAX_QUEUED)


class CommandBody(BaseModel):
    command: str = Field(..., pattern=r"^[a-z_]{1,32}$")
    value: Any = None


class IdsBridge:
    """Latest IDS status plus the command queue. Thread-safe; no persistence (live data only)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._status: dict[str, Any] | None = None
        self._status_at: float | None = None
        self._commands: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._seq = itertools.count(1)

    def _expire(self, now: float) -> None:
        for c in self._commands.values():
            if c["state"] == "queued" and now - c["queued_at"] > COMMAND_PICKUP_S:
                c.update(state="expired", ok=False, message=PICKUP_MISSED)
            elif c["state"] == "sent" and now - c["sent_at"] > COMMAND_ACK_S:
                c.update(state="expired", ok=False, message=ACK_MISSED)
        while len(self._commands) > MAX_KEPT:
            self._commands.popitem(last=False)

    def exchange(
        self, status: dict[str, Any] | None, acks: list[BridgeAck]
    ) -> list[dict[str, Any]]:
        """The IDS side: store status and acks, hand over the queued commands."""
        with self._lock:
            now = self._clock()
            if status is not None:
                self._status, self._status_at = status, now
            for a in acks:
                c = self._commands.get(a.id)
                if c and c["state"] in ("queued", "sent"):
                    c.update(state="done", ok=a.ok, message=a.message)
            self._expire(now)
            out = []
            for c in self._commands.values():
                if c["state"] == "queued":
                    c.update(state="sent", sent_at=now)
                    out.append({"id": c["id"], "command": c["command"], "value": c["value"]})
            return out

    def status(self) -> dict[str, Any]:
        with self._lock:
            age = None if self._status_at is None else round(self._clock() - self._status_at, 2)
            return {"status": self._status, "age_s": age}

    def queue(self, command: str, value: Any) -> str:
        with self._lock:
            now = self._clock()
            self._expire(now)
            if sum(c["state"] == "queued" for c in self._commands.values()) >= MAX_QUEUED:
                raise HTTPException(429, "too many IDS commands waiting")
            cid = f"vpi-{next(self._seq)}-{int(time.time() * 1000) % 100000}"
            self._commands[cid] = {"id": cid, "command": command, "value": value, "state": "queued",
                                   "queued_at": now, "ok": None, "message": ""}
            return cid

    def result(self, cid: str) -> dict[str, Any]:
        with self._lock:
            self._expire(self._clock())
            c = self._commands.get(cid)
            if c is None:
                raise HTTPException(404, "unknown IDS command")
            return {"id": cid, "state": c["state"], "ok": c["ok"], "message": c["message"]}


def build_ids_bridge_router(bridge: IdsBridge) -> APIRouter:
    r = APIRouter()

    @r.post("/api/ids/bridge")
    def ids_bridge(body: BridgeBody, request: Request) -> dict[str, Any]:
        # Only the IDS GUI on this PC may report the IDS: never a remote-access visitor.
        if is_tunnel_request({k.lower(): v for k, v in request.headers.items()}):
            raise HTTPException(403, "the IDS bridge is local only")
        return {"commands": bridge.exchange(body.status, body.acks)}

    @r.get("/api/ids/status")
    def ids_status() -> dict[str, Any]:
        return bridge.status()

    @r.post("/api/ids/commands")
    def ids_command(body: CommandBody) -> dict[str, str]:
        return {"id": bridge.queue(body.command, body.value)}

    @r.get("/api/ids/commands/{cid}")
    def ids_command_result(cid: str) -> dict[str, Any]:
        return bridge.result(cid)

    return r


__all__ = ["IdsBridge", "build_ids_bridge_router"]
