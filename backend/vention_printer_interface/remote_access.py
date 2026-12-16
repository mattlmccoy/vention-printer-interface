"""Remote access: reach this operator from anywhere through a Cloudflare quick tunnel.

Everything that comes through the tunnel is behind a passcode.

The operator listens on 127.0.0.1 only. ``cloudflared tunnel --url http://127.0.0.1:<port>`` dials
OUT to Cloudflare (no admin rights, no VPN, no inbound firewall rule) and gets a random
``https://<words>.trycloudflare.com`` address that forwards to this operator.

Anything that arrives through the tunnel is gated by ``RemoteGate``: it needs a session cookie that
only ``POST /api/remote/login`` with the passcode hands out. Requests made on this PC itself
(``localhost``) never see the gate. Tunnel traffic is recognised by the headers Cloudflare's edge
adds (``cf-connecting-ip``) or by its ``*.trycloudflare.com`` host; a client can't remove either.

Every time the tunnel comes up with a new address it is written to ``link_dir`` (by default the
experiments folder, which lives in Dropbox), so the address can be found from another computer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote

log = logging.getLogger(__name__)

COOKIE = "vpi_remote"
SESSION_DAYS = 30
MIN_PASSCODE = 8
LINK_FILE = "VPI remote link.html"
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
# Paths a not-yet-logged-in tunnel visitor may load: the login page and its API.
OPEN_PATHS = ("/remote-login", "/api/remote/login")
LOCK_AFTER = 5  # failed logins from one address before a lockout
LOCK_S = 60.0

CLOUDFLARED_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
)


# ---------------------------------------------------------------------------------------- config
@dataclass
class RemoteConfig:
    """Persisted in ``<experiments root>/.remote_access.json``. Never holds the passcode itself."""

    autostart: bool = False
    passcode_salt: str | None = None
    passcode_hash: str | None = None
    secret: str = field(default_factory=lambda: secrets.token_hex(32))  # signs session cookies
    link_dir: str | None = None
    cloudflared: str | None = None

    @property
    def has_passcode(self) -> bool:
        return bool(self.passcode_hash and self.passcode_salt)

    @classmethod
    def load(cls, path: Path) -> RemoteConfig:
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError):
            return cls()
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        return cls(**known)

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2))
        os.replace(tmp, path)


def _hash(passcode: str, salt: str) -> str:
    return hashlib.scrypt(passcode.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def set_passcode(cfg: RemoteConfig, passcode: str) -> None:
    """New passcode; also rotates the cookie secret, so every remote session must log in again."""
    if len(passcode) < MIN_PASSCODE:
        raise ValueError(f"the passcode must be at least {MIN_PASSCODE} characters")
    cfg.passcode_salt = secrets.token_hex(16)
    cfg.passcode_hash = _hash(passcode, cfg.passcode_salt)
    cfg.secret = secrets.token_hex(32)


def check_passcode(cfg: RemoteConfig, passcode: str) -> bool:
    if not cfg.has_passcode:
        return False
    assert cfg.passcode_salt is not None and cfg.passcode_hash is not None
    return hmac.compare_digest(_hash(passcode, cfg.passcode_salt), cfg.passcode_hash)


def make_session(cfg: RemoteConfig, now: float | None = None) -> str:
    exp = int((now or time.time()) + SESSION_DAYS * 86400)
    sig = hmac.new(bytes.fromhex(cfg.secret), str(exp).encode(), hashlib.sha256).digest()
    return f"{exp}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}"


def session_ok(cfg: RemoteConfig, token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    exp_s, sig = token.split(".", 1)
    if not exp_s.isdigit() or int(exp_s) < (now or time.time()):
        return False
    want = hmac.new(bytes.fromhex(cfg.secret), exp_s.encode(), hashlib.sha256).digest()
    return hmac.compare_digest(base64.urlsafe_b64encode(want).decode().rstrip("="), sig)


def is_tunnel_request(headers: dict[str, str]) -> bool:
    """True for a request that came through Cloudflare (i.e. from outside this PC)."""
    if headers.get("cf-connecting-ip") or headers.get("cf-ray"):
        return True
    host = headers.get("host", "").lower()
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return name.endswith(".trycloudflare.com")


def cookie_value(headers: dict[str, str], name: str = COOKIE) -> str | None:
    for part in headers.get("cookie", "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return None


# ---------------------------------------------------------------------------------- login limits
class LoginLimiter:
    """Per-address lockout after repeated wrong passcodes (Cloudflare gives the real client IP)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._fails: dict[str, list[float]] = {}
        self._clock = clock

    def locked_for(self, who: str) -> float:
        now = self._clock()
        recent = [t for t in self._fails.get(who, []) if now - t < LOCK_S]
        self._fails[who] = recent
        return LOCK_S - (now - recent[-LOCK_AFTER]) if len(recent) >= LOCK_AFTER else 0.0

    def failed(self, who: str) -> None:
        self._fails.setdefault(who, []).append(self._clock())

    def succeeded(self, who: str) -> None:
        self._fails.pop(who, None)


# ------------------------------------------------------------------------------------ ASGI gate
class RemoteGate:
    """ASGI middleware: tunnel requests need a valid session cookie; local ones pass untouched.
    Covers websockets too (FastAPI's http middleware doesn't)."""

    def __init__(self, app: Any, cfg_fn: Callable[[], RemoteConfig]) -> None:
        self.app, self.cfg_fn = app, cfg_fn

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        path = scope.get("path", "")
        if not is_tunnel_request(headers) or path in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        cfg = self.cfg_fn()
        if cfg.has_passcode and session_ok(cfg, cookie_value(headers)):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4401})
            return
        if path.startswith("/api/"):
            body = json.dumps({"detail": "remote access: log in first"}).encode()
            await _respond(send, 401, body, b"application/json")
            return
        qs = scope.get("query_string", b"").decode()
        target = path + (f"?{qs}" if qs else "")
        await _respond(send, 302, b"", b"text/plain",
                       [(b"location", f"/remote-login?next={quote(target)}".encode())])


async def _respond(send: Any, status: int, body: bytes, ctype: bytes,
                   extra: list[tuple[bytes, bytes]] | None = None) -> None:
    headers = [(b"content-type", ctype), (b"content-length", str(len(body)).encode()),
               (b"cache-control", b"no-store"), *(extra or [])]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def safe_next(query: str) -> str:
    """The post-login redirect target: same-site paths only."""
    nxt = (parse_qs(query).get("next") or ["/"])[0]
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else "/"


LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Binder Jet Console - remote login</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#090d13;color:#dfe5ee;font:15px/1.5 system-ui,sans-serif}
form{width:min(360px,90vw);background:#0e141d;border:1px solid #1d2633;border-radius:12px;
padding:28px}
h1{margin:0 0 6px;font:700 14px ui-monospace,monospace;letter-spacing:.12em}
p{margin:0 0 18px;color:#93a0b2;font-size:13px}
input{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #2a3442;
background:#090d13;color:#dfe5ee;font-size:16px}
button{margin-top:14px;width:100%;min-height:44px;border:0;border-radius:8px;background:#f2a33a;
color:#1a1206;font-weight:600;font-size:15px;cursor:pointer}
#m{min-height:20px;margin-top:10px;color:#ff8a8a;font-size:13px}
</style></head><body>
<form id="f"><h1>VENTION PRINTER INTERFACE</h1>
<p>Remote access to the lab PC. Enter the passcode set on that PC.</p>
<label for="p" style="font-size:13px;color:#93a0b2">Passcode</label>
<input id="p" type="password" autocomplete="current-password" autofocus required>
<button type="submit">Log in</button><div id="m" role="alert"></div></form>
<script>
document.getElementById('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  const m = document.getElementById('m'); m.textContent = '';
  const r = await fetch('/api/remote/login', {method: 'POST',
    headers: {'content-type': 'application/json', 'x-vpi-client': '1'},
    body: JSON.stringify({passcode: document.getElementById('p').value})});
  if (r.ok) { location.replace(__NEXT__); return; }
  let d = 'Login failed'; try { d = (await r.json()).detail || d; } catch (_) {}
  m.textContent = d;
});
</script></body></html>"""


def login_page(next_path: str) -> str:
    return LOGIN_PAGE.replace("__NEXT__", json.dumps(next_path))


# ------------------------------------------------------------------------------------ cloudflared
def find_cloudflared(configured: str | None = None) -> Path | None:
    exe = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"
    cands = [configured] if configured else []
    which = shutil.which("cloudflared")
    cands += [which] if which else []
    home = Path.home()
    cands += [str(home / "tools" / "cloudflared" / exe), str(home / ".vpi" / "bin" / exe),
              "/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared"]
    for c in cands:
        if c and Path(c).is_file():
            return Path(c)
    return None


def install_hint() -> str:
    if sys.platform == "win32":
        return ("New-Item -ItemType Directory -Force $HOME\\tools\\cloudflared | Out-Null; "
                f"Invoke-WebRequest -UseBasicParsing '{CLOUDFLARED_URL}' "
                "-OutFile $HOME\\tools\\cloudflared\\cloudflared.exe")
    if sys.platform == "darwin":
        return "brew install cloudflared"
    return "see https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"


class Tunnel:
    """One cloudflared quick tunnel, restarted with backoff if it dies while wanted."""

    def __init__(self, port: int, exe_fn: Callable[[], Path | None],
                 on_url: Callable[[str | None], None] | None = None,
                 popen: Callable[..., Any] = subprocess.Popen) -> None:
        self.port, self._exe_fn, self._on_url, self._popen = port, exe_fn, on_url, popen
        self._lock = threading.Lock()
        self._proc: Any = None
        self._want = False
        self.url: str | None = None
        self.state = "stopped"  # stopped | starting | running | error
        self.error: str | None = None
        self.started_at: float | None = None
        self.log: deque[str] = deque(maxlen=60)
        self._backoff = 2.0

    def start(self) -> None:
        with self._lock:
            self._want = True
            if self._proc is not None and self._proc.poll() is None:
                return
            self._spawn()

    def _spawn(self) -> None:
        exe = self._exe_fn()
        if exe is None:
            self.state, self.error = "error", "cloudflared is not installed on this PC"
            self._want = False
            return
        cmd = [str(exe), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            proc = self._popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               encoding="utf-8", errors="replace", creationflags=flags)
        except OSError as exc:
            self.state, self._want = "error", False
            self.error = f"could not start cloudflared: {exc}"
            return
        self._proc, self.state, self.error = proc, "starting", None
        self.started_at = time.time()
        threading.Thread(target=self._read, args=(proc,), name="cloudflared", daemon=True).start()

    def _read(self, proc: Any) -> None:
        for line in proc.stdout:
            line = line.rstrip()
            self.log.append(line)
            if proc is not self._proc:
                continue  # stopped or replaced: a late banner line must not revive its state
            m = URL_RE.search(line)
            if m and m.group(0) != self.url:
                self.url = m.group(0)
                self._notify(self.url)
            if "Registered tunnel connection" in line:
                self.state, self._backoff = "running", 2.0
        proc.wait()
        with self._lock:
            if proc is not self._proc:
                return
            self._proc = None
            self.url = None
            self._notify(None)
            if not self._want:
                self.state = "stopped"
                return
            self.state, self.error = "error", f"cloudflared exited ({proc.returncode}); restarting"
            delay, self._backoff = self._backoff, min(60.0, self._backoff * 2)
        threading.Timer(delay, self._restart_if_wanted).start()

    def _restart_if_wanted(self) -> None:
        with self._lock:
            if self._want and self._proc is None:
                self._spawn()

    def _notify(self, url: str | None) -> None:
        if self._on_url is not None:
            try:
                self._on_url(url)
            except Exception:  # noqa: BLE001 - a link-file problem must not kill the tunnel
                log.exception("remote link update failed")

    def stop(self) -> None:
        with self._lock:
            self._want = False
            proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        had_tunnel = proc is not None or self.url is not None
        self.state, self.url = "stopped", None
        if had_tunnel:  # never overwrite a link this computer didn't publish (e.g. the lab PC's)
            self._notify(None)

    def status(self) -> dict[str, Any]:
        return {"state": self.state, "url": self.url, "error": self.error,
                "started_at": self.started_at, "log": list(self.log)[-12:]}


def write_link_file(link_dir: Path, url: str | None) -> Path:
    """An HTML file in the shared folder that opens the current tunnel address."""
    link_dir.mkdir(parents=True, exist_ok=True)
    path = link_dir / LINK_FILE
    stamp = time.strftime("%Y-%m-%d %H:%M")
    if url:
        u = html.escape(url, quote=True)
        body = (f'<meta http-equiv="refresh" content="0;url={u}">'
                f'<p>Opening <a href="{u}">{u}</a> (lab PC remote access, link from {stamp}).</p>')
    else:
        body = f"<p>Remote access to the lab PC is off (since {stamp}).</p>"
    path.write_text(f"<!doctype html><html><head><meta charset='utf-8'>"
                    f"<title>VPI remote link</title></head><body>{body}</body></html>")
    return path


# ---------------------------------------------------------------------------------------- service
class RemoteAccess:
    """Config + tunnel + login limiter for one operator."""

    def __init__(self, root: Path, port: int, *,
                 popen: Callable[..., Any] = subprocess.Popen) -> None:
        self.path = root / ".remote_access.json"
        self.default_link_dir = root
        # Nothing is written until a passcode is set (set_passcode also makes the cookie secret).
        self.cfg = RemoteConfig.load(self.path)
        self.limiter = LoginLimiter()
        self.link_error: str | None = None
        self.tunnel = Tunnel(port, lambda: find_cloudflared(self.cfg.cloudflared),
                             on_url=self._on_url, popen=popen)

    @property
    def link_dir(self) -> Path:
        return Path(self.cfg.link_dir) if self.cfg.link_dir else self.default_link_dir

    def _on_url(self, url: str | None) -> None:
        try:
            write_link_file(self.link_dir, url)
            self.link_error = None
        except OSError as exc:
            self.link_error = f"could not write the link file: {exc}"
            raise

    def save(self) -> None:
        self.cfg.save(self.path)

    def start(self) -> None:
        if not self.cfg.has_passcode:
            raise RuntimeError("set a passcode before turning remote access on")
        self.tunnel.start()

    def autostart(self) -> None:
        if self.cfg.autostart and self.cfg.has_passcode:
            self.tunnel.start()

    def status(self) -> dict[str, Any]:
        exe = find_cloudflared(self.cfg.cloudflared)
        return {
            **self.tunnel.status(),
            "has_passcode": self.cfg.has_passcode,
            "autostart": self.cfg.autostart,
            "link_file": str(self.link_dir / LINK_FILE),
            "link_error": self.link_error,
            "cloudflared": str(exe) if exe else None,
            "install_hint": None if exe else install_hint(),
        }
