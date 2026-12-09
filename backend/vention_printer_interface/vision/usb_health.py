"""Windows USB camera health: can Windows itself see the cameras?

When a USB camera fails to enumerate (bad power, cable or hub), Windows shows it as "Unknown USB
Device (Device Descriptor Request Failed)", problem code 43, and the browser simply has no camera:
"Grant camera access" can't help. This asks Windows (no admin needed) which USB Video Class
cameras are present, when the missing ones were last seen, and which USB devices failed with
code 43, and turns that into one plain instruction for the console.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

CODE_43 = 43
CACHE_S = 10.0

# One PowerShell call. Cameras = every UVC device Windows knows (Service usbvideo), present or not;
# failed = present USB devices with problem code 43. Dates without fractional seconds so Python's
# fromisoformat reads them.
PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
function D($v) { if ($v) { ([datetime]$v).ToString("yyyy-MM-ddTHH:mm:sszzz") } else { $null } }
$keys = 'DEVPKEY_Device_LastArrivalDate', 'DEVPKEY_Device_LastRemovalDate'
$cams = @(Get-PnpDevice |
  Where-Object { $_.Service -eq 'usbvideo' } |
  ForEach-Object {
    $p = Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName $keys
    [pscustomobject]@{ id = $_.InstanceId; name = $_.FriendlyName; present = [bool]$_.Present;
      arrived = D (($p | Where-Object KeyName -match 'Arrival').Data);
      removed = D (($p | Where-Object KeyName -match 'Removal').Data) } })
$failed = @(Get-CimInstance Win32_PnPEntity |
  Where-Object { $_.ConfigManagerErrorCode -eq 43 -and $_.PNPDeviceID -like 'USB\*' } |
  ForEach-Object {
    $loc = Get-PnpDeviceProperty -InstanceId $_.PNPDeviceID -KeyName DEVPKEY_Device_LocationInfo
    [pscustomobject]@{ id = $_.PNPDeviceID; name = $_.Name; code = 43; location = $loc.Data } })
[pscustomobject]@{ cameras = $cams; failed = $failed } | ConvertTo-Json -Depth 4 -Compress
"""

_cache: tuple[float, dict[str, Any]] | None = None


def _as_list(v: Any) -> list[dict[str, Any]]:
    """ConvertTo-Json writes a one-element array as a bare object, and an empty one as null."""
    if v is None:
        return []
    return [v] if isinstance(v, dict) else list(v)


def _when(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso)
        return f"{dt.day} {dt:%b %H:%M}"
    except ValueError:
        return iso


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def assess(raw: dict[str, Any]) -> dict[str, Any]:
    """Raw PowerShell output -> state (ok / partial / usb_failed / missing) and one message."""
    cams = _as_list(raw.get("cameras"))
    failed = [f for f in _as_list(raw.get("failed")) if int(f.get("code") or 0) == CODE_43]
    present = [c for c in cams if c.get("present")]
    removals = [str(c["removed"]) for c in cams if not c.get("present") and c.get("removed")]
    last_seen = max(removals, key=lambda s: datetime.fromisoformat(s)) if removals else None
    seen = _when(last_seen)
    seen_txt = f" The cameras were last seen {seen}." if seen else ""
    replug = ("Unplug the camera hub's power and the cameras, wait 10 s and plug them back in, "
              "ideally straight into a powered USB 3 port on the PC.")
    if present and not failed:
        state, msg = "ok", None
    elif present:
        state = "partial"
        msg = (f"{_plural(len(present), 'camera')} connected, but Windows can't read "
               f"{_plural(len(failed), 'other USB device')} (error code 43, \"device descriptor "
               f"request failed\"). If a camera is missing: {replug}")
    elif failed:
        state = "usb_failed"
        msg = (f"Windows can't read {_plural(len(failed), 'USB device')} on the camera hub (error "
               f"code 43, \"device descriptor request failed\"), so the browser has no camera to "
               f"open and granting access won't help.{seen_txt} {replug}")
    else:
        state = "missing"
        msg = ("Windows doesn't see any camera plugged in"
               + (f" (last seen {seen})" if seen else "")
               + ". Check the camera cables and the USB hub's power.")
    return {"supported": True, "state": state, "message": msg, "present": len(present),
            "failed": failed, "last_seen": last_seen}


def usb_camera_health(run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
                      use_cache: bool = True) -> dict[str, Any]:
    """Windows only (``{"supported": False}`` elsewhere). Cached for a few seconds: the query
    takes ~1-2 s and every camera tile may ask."""
    global _cache
    if sys.platform != "win32":
        return {"supported": False}
    now = time.monotonic()
    if use_cache and _cache is not None and now - _cache[0] < CACHE_S:
        return _cache[1]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_SCRIPT],
                  capture_output=True, text=True, timeout=20, creationflags=flags)
        if res.returncode != 0 or not res.stdout.strip():
            raise RuntimeError((res.stderr or "no output").strip()[:300])
        out = assess(json.loads(res.stdout))
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        out = {"supported": True, "state": "unknown", "message": None, "error": str(exc)}
    _cache = (now, out)
    return out
