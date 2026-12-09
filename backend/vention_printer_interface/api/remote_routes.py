"""Remote access routes: tunnel on/off, passcode, and the login used by tunnel visitors.

Turning the tunnel on or off and changing the passcode are only allowed from this PC itself: a
remote visitor can't lock the lab out or switch off the connection they are using.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from vention_printer_interface.remote_access import (
    COOKIE,
    SESSION_DAYS,
    RemoteAccess,
    check_passcode,
    is_tunnel_request,
    login_page,
    make_session,
    safe_next,
    set_passcode,
)


class LoginBody(BaseModel):
    passcode: str


class RemoteConfigBody(BaseModel):
    passcode: str | None = None
    autostart: bool | None = None
    link_dir: str | None = None
    cloudflared: str | None = None


def _headers(request: Request) -> dict[str, str]:
    return {k.lower(): v for k, v in request.headers.items()}


def build_remote_router(ra: RemoteAccess, event_fn: Any) -> APIRouter:
    r = APIRouter()

    def local_only(request: Request, what: str) -> None:
        if is_tunnel_request(_headers(request)):
            raise HTTPException(403, f"{what} only from the lab PC itself, not over remote access")

    @r.get("/remote-login", include_in_schema=False)
    def login_form(request: Request) -> HTMLResponse:
        return HTMLResponse(login_page(safe_next(request.url.query)),
                            headers={"cache-control": "no-store"})

    @r.post("/api/remote/login")
    def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        h = _headers(request)
        who = h.get("cf-connecting-ip") or (request.client.host if request.client else "?")
        wait = ra.limiter.locked_for(who)
        if wait > 0:
            raise HTTPException(429, f"too many wrong passcodes, try again in {wait:.0f} s")
        if not check_passcode(ra.cfg, body.passcode):
            ra.limiter.failed(who)
            event_fn("remote_login_failed", {"from": who})
            raise HTTPException(401, "wrong passcode")
        ra.limiter.succeeded(who)
        response.set_cookie(COOKIE, make_session(ra.cfg), max_age=SESSION_DAYS * 86400,
                            httponly=True, samesite="lax", secure=is_tunnel_request(h), path="/")
        event_fn("remote_login", {"from": who})
        return {"ok": True}

    @r.post("/api/remote/logout")
    def logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @r.get("/api/remote/status")
    def status(request: Request) -> dict[str, Any]:
        return {**ra.status(), "via_tunnel": is_tunnel_request(_headers(request))}

    @r.put("/api/remote/config")
    def put_config(body: RemoteConfigBody, request: Request) -> dict[str, Any]:
        local_only(request, "remote-access settings can be changed")
        if body.passcode is not None:
            try:
                set_passcode(ra.cfg, body.passcode)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        if body.autostart is not None:
            ra.cfg.autostart = body.autostart
        if body.link_dir is not None:
            if body.link_dir and not Path(body.link_dir).is_dir():
                raise HTTPException(400, f"folder not found: {body.link_dir}")
            ra.cfg.link_dir = body.link_dir or None
        if body.cloudflared is not None:
            if body.cloudflared and not Path(body.cloudflared).is_file():
                raise HTTPException(400, f"file not found: {body.cloudflared}")
            ra.cfg.cloudflared = body.cloudflared or None
        ra.save()
        event_fn("remote_config", {"passcode_changed": body.passcode is not None,
                                   "autostart": ra.cfg.autostart})
        return {**ra.status(), "via_tunnel": False}

    @r.post("/api/remote/start")
    def start(request: Request) -> dict[str, Any]:
        local_only(request, "remote access can be turned on")
        try:
            ra.start()
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        event_fn("remote_start", None)
        return {**ra.status(), "via_tunnel": False}

    @r.post("/api/remote/stop")
    def stop(request: Request) -> dict[str, Any]:
        local_only(request, "remote access can be turned off")
        ra.tunnel.stop()
        event_fn("remote_stop", None)
        return {**ra.status(), "via_tunnel": False}

    return r
