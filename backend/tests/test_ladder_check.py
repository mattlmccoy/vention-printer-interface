"""Nozzle check: find the missing dashes in a photo of the printed ladder."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from vention_printer_interface.analysis.ladder_check import analyze_ladder
from vention_printer_interface.analysis.nozzle_ladder import ladder_layout

PHOTO_MM = 0.1  # 10 px/mm: neighbours in a step (16 x 35 um) are ~5.6 px apart


def photo(layout: dict, dead: set[int], *, k: int = 0, mm: float = PHOTO_MM, seed: int = 0,
          offset: tuple[int, int] = (30, 40)) -> tuple[np.ndarray, np.ndarray]:
    """pre/post photos of the printed ladder: each live nozzle leaves a ~1.6 px dark line."""
    rng = np.random.default_rng(seed)
    s = (25.4 / layout["dpi"]) / mm
    h, w = int(layout["height"] * s) + 2, int(layout["width"] * s) + 2
    ink = np.zeros((h, w), np.float32)
    bar = int(round(layout["bar_px"] * s))
    ink[:, :bar] = 1.0
    ink[: int(np.ceil(layout["end_bar_rows"] * s)), w - 2 - bar:w - 2] = 1.0
    ys = np.arange(h)[:, None]
    for d in layout["dashes"]:
        if d["nozzle"] in dead:
            continue
        yc = (d["row"] + 0.5) * s
        band = np.clip(1.0 - np.abs(ys - yc) / 0.8, 0, 1)[:, 0]  # spreads ~±0.8 px
        x0, x1 = int(d["x0"] * s), int(np.ceil(d["x1"] * s))
        ink[:, x0:x1] = np.maximum(ink[:, x0:x1], band[:, None])
    ink = np.rot90(ink, k)
    canvas_h, canvas_w = ink.shape[0] + 80, ink.shape[1] + 100
    pre = np.clip(rng.normal(190, 2.5, (canvas_h, canvas_w)), 0, 255)
    post = pre.copy()
    y, x = offset
    post[y:y + ink.shape[0], x:x + ink.shape[1]] -= 55 * ink
    return pre.astype(np.uint8), np.clip(post, 0, 255).astype(np.uint8)


@pytest.fixture
def lay() -> dict:
    return ladder_layout(first=1, last=320, groups=16, dash_mm=2.0, gap_mm=1.0, bar_mm=1.5)


def test_all_nozzles_firing(lay: dict) -> None:
    pre, post = photo(lay, set())
    r = analyze_ladder(post, lay, photo_mm_per_px=PHOTO_MM, pre=pre)
    assert r["status"] == "ok" and r["resolvable"] is True
    assert r["missing"] == [] and r["checked"] == 320 and r["bars_visible"] is True


@pytest.mark.parametrize("k", [0, 1, 2, 3])
def test_finds_dead_nozzles_in_any_orientation(lay: dict, k: int) -> None:
    dead = {7, 37, 200, 201, 319}
    pre, post = photo(lay, dead, k=k)
    r = analyze_ladder(post, lay, photo_mm_per_px=PHOTO_MM, pre=pre)
    assert r["status"] == "ok", r
    assert set(r["missing"]) == dead
    assert r["meteor_list"] == "1:7,1:37,1:200,1:201,1:319"


def test_a_camera_too_coarse_says_so(lay: dict) -> None:
    pre, post = photo(lay, set(), mm=0.3)  # 16 nozzles = 1.9 px: can't separate dashes
    r = analyze_ladder(post, lay, photo_mm_per_px=0.3, pre=pre)
    assert r["resolvable"] is False and r["status"] == "too_coarse"
    assert "groups" in r["message"]


def test_nothing_printed_is_not_visible(lay: dict) -> None:
    pre, _ = photo(lay, set())
    r = analyze_ladder(pre.copy(), lay, photo_mm_per_px=PHOTO_MM, pre=pre)
    assert r["status"] == "not_visible"


def test_offset_span_reports_real_nozzle_numbers() -> None:
    lay = ladder_layout(first=1001, last=1160, groups=16)
    pre, post = photo(lay, {1050})
    r = analyze_ladder(post, lay, photo_mm_per_px=PHOTO_MM, pre=pre)
    assert r["missing"] == [1050] and r["meteor_list"] == "1:1050"


# ------------------------------------------------------------------------------ through the API
def test_api_nozzle_check_on_a_recorded_run(tmp_path: Path) -> None:
    import json as _json

    import cv2
    from fastapi.testclient import TestClient

    from vention_printer_interface.analysis.nozzle_ladder import write_ladder_job
    from vention_printer_interface.api.app import create_app

    jobs = tmp_path / "jobs"
    jobs.mkdir()
    d = write_ladder_job(jobs, first=1, last=320, groups=16)
    lay = _json.loads((d / "nozzle_ladder.json").read_text())
    pre, post = photo(lay, {37, 200})
    run = tmp_path / "exp" / "20261209_150000_ladder"
    lay_dir = run / "vision" / "layer_0003"
    lay_dir.mkdir(parents=True)
    recs = []
    for stage, img in (("pre_jet", pre), ("post_jet", post)):
        cv2.imwrite(str(lay_dir / f"{stage}.webp"), img, [cv2.IMWRITE_WEBP_QUALITY, 101])
        (lay_dir / f"{stage}.json").write_text(_json.dumps(
            {"registered_space": {"mm_per_px": PHOTO_MM}}))
        recs.append({"layer": 3, "cad_layer": 1, "stage": stage,
                     "registered": f"vision/layer_0003/{stage}.webp"})
    (run / "vision" / "manifest.json").write_text(_json.dumps(recs))
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
                     jobs_roots=[jobs])
    with TestClient(app) as c:
        r = c.get(f"/api/analysis/{run.name}/nozzle-check", params={"folder": d.name})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["layer"] == 3
    assert body["missing"] == [37, 200] and body["meteor_list"] == "1:37,1:200"
