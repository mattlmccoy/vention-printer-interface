"""``vpi-serve --relay``: run this computer's operator as a relay to the lab PC.

The lab PC's operator is reachable from anywhere through its remote-access tunnel (see
``remote_access``), but the address changes every time the tunnel restarts and visitors must log in
on a Cloudflare page. In relay mode the operator on another computer (e.g. the Mac) does that
itself:

- it reads the lab's current address from ``VPI remote link.html`` (written by the lab PC into the
  shared Dropbox folder), re-reading it whenever the lab can't be reached;
- it logs in with the passcode saved on this computer and keeps the session;
- it forwards every request and websocket, so the console on this computer (``localhost:8020`` or
  the GitHub Pages console) drives the lab PC as if it were local.

Nothing runs locally in this mode: no cameras, no Meteor, no controller of its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import platform
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from vention_printer_interface import __version__
from vention_printer_interface.build_info import operator_build
from vention_printer_interface.remote_access import COOKIE

log = logging.getLogger(__name__)

# The link file is ``<meta http-equiv="refresh" content="0;url=URL">`` while the tunnel is on.
_REFRESH = re.compile(r'content="0;url=(https?://[^"\s]+)"', re.I)
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
       "transfer-encoding", "upgrade", "host", "content-length", "cookie"}
RESP_DROP = {"connection", "keep-alive", "transfer-encoding", "set-cookie"}
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
# Same as api.app.LOCAL_ORIGIN_RE (not imported: that module pulls in the whole operator).
LOCAL_ORIGIN_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$")
LAB_DOWN = (502, 503, 504, 530)  # 530 = Cloudflare: tunnel gone / not published yet


class RelayError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def read_link_url(path: Path) -> str | None:
    """The lab's current address from the link file, or None when remote access is off."""
    try:
        m = _REFRESH.search(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return m.group(1).rstrip("/") if m else None


class LabLink:
    """Where the lab is, and a logged-in session to it."""

    def __init__(self, link_file: Path, passcode: str,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.link_file, self._passcode = link_file, passcode
        self.url: str | None = None
        self.token: str | None = None
        self.last_error: str | None = None
        self._lock = asyncio.Lock()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def logged_in(self) -> bool:
        return self.token is not None

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(transport=self._transport, timeout=30.0,
                                             follow_redirects=False)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def current_url(self) -> str | None:
        url = read_link_url(self.link_file)
        if url != self.url:
            self.url, self.token = url, None  # new tunnel: log in again
        return url

    async def login(self) -> None:
        url = await self.current_url()
        if url is None:
            raise RelayError(503, "the lab PC's remote access is off (or its link file is "
                                  f"missing: {self.link_file})")
        try:
            r = await self.client().post(f"{url}/api/remote/login",
                                         json={"passcode": self._passcode},
                                         headers={"x-vpi-client": "1"})
        except httpx.HTTPError as exc:
            raise RelayError(502, f"lab PC unreachable at {url}: {exc}") from exc
        if r.status_code == 401:
            raise RelayError(502, "the lab PC refused the saved passcode; save the current one "
                                  "(vpi-serve --relay ... --save-passcode)")
        if r.status_code != 200 or COOKIE not in r.cookies:
            raise RelayError(502, f"lab PC login failed ({r.status_code})")
        self.token = r.cookies[COOKIE]

    async def ensure(self) -> str:
        async with self._lock:
            await self.current_url()
            if self.token is None:
                await self.login()
            assert self.url is not None
            return self.url

    async def send(self, method: str, path: str, headers: dict[str, str],
                   body: bytes) -> httpx.Response:
        """Forward one request: log in again on an ended session, re-read the link file when the
        lab can't be reached (it may have restarted with a new address). Streams the response."""
        for attempt in range(2):
            try:
                url = await self.ensure()
                req = self.client().build_request(
                    method, f"{url}{path}", content=body,
                    headers={**headers, "cookie": f"{COOKIE}={self.token}"})
                resp = await self.client().send(req, stream=True)
            except httpx.HTTPError as exc:
                self.last_error = str(exc)
                self.token = None
                self.url = None  # re-read the link file and log in again
                if attempt:
                    raise RelayError(502, f"lab PC unreachable: {exc}") from exc
                continue
            if resp.status_code == 401 and attempt == 0:
                await resp.aread()
                if b"remote access" in resp.content:
                    self.token = None
                    await resp.aclose()
                    continue
            if resp.status_code in LAB_DOWN and attempt == 0 and "cf-ray" in resp.headers:
                await resp.aclose()
                self.token, self.url = None, None
                await asyncio.sleep(1.0)
                continue
            self.last_error = None
            return resp
        raise RelayError(502, "lab PC unreachable")

    def status(self) -> dict[str, Any]:
        # version/platform are THIS computer's: /api/health is forwarded, so it is the lab PC's.
        return {"relay": True, "link_file": str(self.link_file), "url": self.url,
                "logged_in": self.logged_in, "last_error": self.last_error,
                "version": __version__, "build": operator_build(), "platform": platform.platform()}


def create_relay_app(link: LabLink, site_origin: str | None = None) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await link.aclose()

    app = FastAPI(title="VPI relay to the lab PC", lifespan=lifespan)

    @app.get("/relay/status")
    async def relay_status(request: Request) -> JSONResponse:
        await link.current_url()
        # Answered here, not by the lab, so the hosted console needs CORS from this app.
        origin = request.headers.get("origin", "")
        ok = origin and (origin == site_origin or LOCAL_ORIGIN_RE.match(origin))
        return JSONResponse(link.status(),
                            headers={"access-control-allow-origin": origin} if ok else None)

    @app.websocket("/{path:path}")
    async def relay_ws(sock: WebSocket, path: str) -> None:
        try:
            url = await link.ensure()
        except RelayError as exc:
            await sock.close(code=1011, reason=exc.detail[:120])
            return
        target = re.sub(r"^http", "ws", url) + "/" + path
        if sock.url.query:
            target += "?" + sock.url.query
        await sock.accept()
        try:
            async with websockets.connect(
                target, additional_headers={"cookie": f"{COOKIE}={link.token}"},
                max_size=None, open_timeout=20,
            ) as upstream:
                async def down() -> None:
                    async for msg in upstream:
                        if isinstance(msg, bytes):
                            await sock.send_bytes(msg)
                        else:
                            await sock.send_text(msg)

                async def up() -> None:
                    while True:
                        m = await sock.receive()
                        if m["type"] == "websocket.disconnect":
                            return
                        if m.get("text") is not None:
                            await upstream.send(m["text"])
                        elif m.get("bytes") is not None:
                            await upstream.send(m["bytes"])

                tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
                _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
        except (OSError, websockets.WebSocketException, WebSocketDisconnect) as exc:
            log.info("relay websocket %s ended: %s", path, exc)
        with contextlib.suppress(RuntimeError):
            await sock.close()

    @app.api_route("/{path:path}", methods=METHODS)
    async def relay_http(request: Request, path: str) -> Response:
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        # Bodies are passed through raw, so ask the lab for exactly the encoding this client
        # accepts (httpx would otherwise request gzip on its behalf).
        headers.setdefault("accept-encoding", "identity")
        target = "/" + path + (f"?{request.url.query}" if request.url.query else "")
        try:
            resp = await link.send(request.method, target, headers, await request.body())
        except RelayError as exc:
            return JSONResponse({"detail": f"relay: {exc.detail}"}, exc.status)
        out = {k: v for k, v in resp.headers.items() if k.lower() not in RESP_DROP}
        return StreamingResponse(resp.aiter_raw(), status_code=resp.status_code, headers=out,
                                 background=BackgroundTask(resp.aclose))

    return app
