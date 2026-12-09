"""Windows USB camera health: name the USB failure when Windows can't see the cameras at all."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from vention_printer_interface.api.app import create_app
from vention_printer_interface.vision import usb_health
from vention_printer_interface.vision.usb_health import assess, usb_camera_health

ELP_A = {"id": r"USB\VID_32E4&PID_2020&MI_00\9&29384057&0&0000", "name": "20MP U3 Camera",
         "present": False, "arrived": "2026-12-07T16:43:36-05:00",
         "removed": "2026-12-08T10:26:14-05:00"}
ELP_B = {**ELP_A, "id": r"USB\VID_32E4&PID_2020&MI_00\9&2B92123F&0&0000"}
OLD = {**ELP_A, "id": r"USB\VID_32E4&PID_2020&MI_00\9&EF4D198&0&0000",
       "arrived": "2026-09-23T16:46:47-04:00", "removed": "2026-09-23T17:21:51-04:00"}
FAILED = [{"id": rf"USB\VID_0000&PID_0002\9&6EBE8D9&0&{p}", "name": "Unknown USB Device "
           "(Device Descriptor Request Failed)", "code": 43, "location": f"Port_#000{p}.Hub_#0009"}
          for p in (2, 4)]


def test_cameras_present_is_ok() -> None:
    h = assess({"cameras": [{**ELP_A, "present": True}], "failed": []})
    assert h["state"] == "ok" and h["message"] is None and h["present"] == 1


def test_usb_failure_names_code_43_and_last_seen() -> None:
    h = assess({"cameras": [ELP_A, ELP_B, OLD], "failed": FAILED})
    assert h["state"] == "usb_failed"
    assert h["present"] == 0 and len(h["failed"]) == 2
    assert h["last_seen"] == "2026-12-08T10:26:14-05:00"  # the latest removal, not the Sept one
    msg = h["message"]
    assert "code 43" in msg and "8 Dec 10:26" in msg
    assert "power" in msg and "USB 3" in msg


def test_no_camera_and_no_failure_says_not_plugged_in() -> None:
    h = assess({"cameras": [ELP_A], "failed": []})
    assert h["state"] == "missing"
    assert "doesn't see any camera" in h["message"] and "8 Dec 10:26" in h["message"]
    never = assess({"cameras": [], "failed": []})
    assert never["state"] == "missing" and "last seen" not in never["message"]


def test_some_cameras_present_but_others_failing() -> None:
    h = assess({"cameras": [{**ELP_A, "present": True}, ELP_B], "failed": FAILED[:1]})
    assert h["state"] == "partial" and h["present"] == 1
    assert "1 camera connected" in h["message"] and "code 43" in h["message"]


def test_single_objects_from_convertto_json_are_accepted() -> None:
    # PowerShell's ConvertTo-Json turns a one-element array into a bare object.
    h = assess({"cameras": {**ELP_A, "present": True}, "failed": FAILED[0]})
    assert h["state"] == "partial"


def test_runs_powershell_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        out = json.dumps({"cameras": [ELP_A], "failed": FAILED})
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(usb_health.sys, "platform", "win32")
    h = usb_camera_health(run=run, use_cache=False)
    assert seen and seen[0][0].lower().startswith("powershell")
    assert h["supported"] is True and h["state"] == "usb_failed"


def test_powershell_failure_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, "", "boom")

    monkeypatch.setattr(usb_health.sys, "platform", "win32")
    h = usb_camera_health(run=run, use_cache=False)
    assert h["supported"] is True and h["state"] == "unknown" and "boom" in h["error"]


def test_not_windows_is_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usb_health.sys, "platform", "darwin")
    assert usb_camera_health(use_cache=False) == {"supported": False}


def test_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = {"supported": True, "state": "usb_failed", "message": "replug", "present": 0,
            "failed": [], "last_seen": None}
    monkeypatch.setattr("vention_printer_interface.api.app.usb_camera_health", lambda: fake)
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05)
    with TestClient(app) as c:
        r = c.get("/api/vision/usb-health")
    assert r.status_code == 200 and r.json() == fake
