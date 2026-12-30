"""Science still color/brightness checks and the browser's camera report.

The color numbers are measured from a real print whose camera was left on auto (126 stills)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi.testclient import TestClient

from vention_printer_interface.api.app import create_app
from vention_printer_interface.vision.still_check import (
    color_warnings,
    lock_warnings,
    parse_camera_report,
    still_color,
)

ROWS = json.loads(
    (Path(__file__).parent / "fixtures/still_color/unlocked_print.json").read_text())["rows"]
CAST_LAYERS = {*range(12, 21), *range(100, 125)}


def _color(row: list[float]) -> dict[str, Any]:
    return {"mean_rgb": row[1:4], "powder_level": row[4]}


def _codes(ws: list[dict[str, str]]) -> set[str]:
    return {w["code"] for w in ws}


def test_every_real_cast_is_flagged_and_no_neutral_still_is() -> None:
    ref = {**_color(ROWS[0]), "layer": 4}
    flagged = {r[0] for r in ROWS[1:] if "color_drift" in _codes(color_warnings(_color(r), ref))}
    assert flagged == CAST_LAYERS


def test_real_exposure_jump_between_the_first_two_stills_is_flagged() -> None:
    ref = {**_color(ROWS[0]), "layer": 4}
    assert "brightness_drift" in _codes(color_warnings(_color(ROWS[1]), ref))
    assert "brightness_drift" not in _codes(color_warnings(_color(ROWS[40]), _color(ROWS[41])))


def test_a_cast_on_the_very_first_still_is_flagged_without_a_reference() -> None:
    by = {r[0]: r for r in ROWS}
    assert _codes(color_warnings(_color(by[103]), None)) == {"color_cast"}
    assert color_warnings(_color(by[50]), None) == []


def test_still_color_reads_bgr_images_as_rgb() -> None:
    img = np.zeros((80, 80, 3), np.uint8)
    img[:] = (10, 20, 30)  # B, G, R
    assert still_color(img)["mean_rgb"] == [30.0, 20.0, 10.0]


def _report(**lock: Any) -> dict[str, Any]:
    ok = {"target": 156, "actual": 156, "status": "locked"}
    return {"label": "cam", "device_id": "abc", "requested": {"width": 5120, "height": 3840},
            "settings": {"exposureTime": 156, "colorTemperature": 4650, "exposureMode": "manual",
                         "whiteBalanceMode": "manual", "focusMode": "manual"},
            "lock": {"exposure": ok, "white_balance": ok, "focus": ok, **lock}}


def test_lock_warnings_only_when_something_is_not_locked() -> None:
    assert lock_warnings(_report()) == []
    bad = {"target": 4650, "actual": 5200, "status": "refused"}
    assert _codes(lock_warnings(_report(white_balance=bad))) == {"white_balance_refused"}
    unk = {"target": 156, "actual": None, "status": "unknown"}
    assert _codes(lock_warnings(_report(exposure=unk))) == {"exposure_unknown"}


def test_missing_report_warns_instead_of_reading_as_fine() -> None:
    assert _codes(lock_warnings(None)) == {"no_camera_values"}


def test_report_maps_to_sidecar_controls_and_never_invents_gain() -> None:
    rep = parse_camera_report(json.dumps(_report()))
    assert rep is not None
    c = rep["controls"]
    assert (c["exposure"], c["white_balance"]) == (156, 4650)
    assert (c["auto_exposure"], c["auto_white_balance"], c["auto_focus"]) == (False, False, False)
    assert c["gain"] is None
    assert parse_camera_report(json.dumps({"settings": {}}))["controls"]["auto_exposure"] is None  # type: ignore[index]


def test_bad_reports_are_dropped_not_raised() -> None:
    for raw in (None, "", "not json", "[1]", "x" * 20000, '{"settings": 3, "lock": [1]}',
                '{"settings":{"exposureTime":{"a":1}},"lock":{"exposure":5}}'):
        parse_camera_report(raw)
    assert parse_camera_report("not json") is None
    assert parse_camera_report('{"settings":{"exposureTime":NaN}}')["controls"]["exposure"] is None  # type: ignore[index]


def _png(bgr: tuple[int, int, int]) -> bytes:
    img = np.zeros((96, 96, 3), np.uint8)
    img[:] = bgr
    img[30:60, 30:60] = 10
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_upload_saves_values_and_returns_drift_against_the_first_still(tmp_path: Path) -> None:
    app = create_app(backend="none", experiments_root=tmp_path, device_enumerator=lambda: [])
    with TestClient(app) as client:
        run = client.post("/api/recording/start", json={"name": "lock"}).json()["run"]
        url = "/api/vision/science/capture"

        def shoot(layer: int, bgr: tuple[int, int, int], rep: dict[str, Any] | None) -> Any:
            p: dict[str, Any] = {"layer": layer, "stage": "post_jet"}
            if rep is not None:
                p["camera"] = json.dumps(rep)
            r = client.post(url, params=p, content=_png(bgr))
            assert r.status_code == 200, r.text
            return r.json()

        assert shoot(4, (130, 130, 130), _report())["warnings"] == []
        assert _codes(shoot(5, (90, 120, 180), _report())["warnings"]) == {"color_drift"}
        assert _codes(shoot(6, (130, 130, 130), None)["warnings"]) == {"no_camera_values"}
        side = json.loads(
            (tmp_path / run / "vision/layer_0005/post_jet.json").read_text())
        assert side["controls"]["exposure"] == 156
        assert side["controls"]["auto_exposure"] is False
        assert side["lock"]["exposure"]["status"] == "locked"
        assert side["camera"]["model"] == "cam" and side["camera"]["device_id"] == "abc"
        assert side["capture"]["requested"] == {"width": 5120, "height": 3840}
        assert side["color"]["reference_layer"] == 4
        assert _codes(side["warnings"]) == {"color_drift"}
        client.post("/api/recording/stop")
