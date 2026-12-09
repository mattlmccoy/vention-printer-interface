"""Per-layer print check: where binder landed (before/after-jetting photos) vs the layer's slice."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vention_printer_interface.analysis.print_check import (
    check_layer,
    jetted_mask,
    overlay_png,
    swath_bands,
)
from vention_printer_interface.api.app import create_app

PAGE_MM = 0.1  # slice image mm/px (made-up, coarse)
PHOTO_MM = 0.2  # photo mm/px: half the slice's resolution
DPI = 254.0  # 0.1 mm per job pixel, so job px = page px here


def slice_page(h: int = 200, w: int = 300) -> np.ndarray:
    """Slice image (white = no print, as WhiteIsZero pages render): a 120 x 240 px part."""
    page = np.full((h, w), 255, np.uint8)
    page[40:160, 30:270] = 0
    return page


def photos(missing_rows: tuple[int, int] | None = None, weak_rows: tuple[int, int] | None = None,
           k: int = 1, flip: bool = False, offset: tuple[int, int] = (40, 50),
           overspray: bool = False, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """pre/post jetting photos at PHOTO_MM. The printed part is the slice at photo scale,
    turned by k*90 deg (and flipped), placed at `offset`; rows are page-frame rows (cross-scan)."""
    rng = np.random.default_rng(seed)
    printed = slice_page() == 0  # page frame, page scale
    if missing_rows:
        printed[missing_rows[0]:missing_rows[1], :] = False  # dead nozzles: a streak along scan
    weak = np.zeros_like(printed)
    if weak_rows:
        weak[weak_rows[0]:weak_rows[1], :] = printed[weak_rows[0]:weak_rows[1], :]
        printed[weak_rows[0]:weak_rows[1], ::2] = False  # half-printed band
    small = printed[::2, ::2]  # to photo scale
    if flip:
        small = np.fliplr(small)
    small = np.rot90(small, k)
    pre = np.clip(rng.normal(190, 4, (260, 300)), 0, 255)
    post = pre.copy()
    y, x = offset
    post[y:y + small.shape[0], x:x + small.shape[1]][small] -= 70
    if overspray:
        post[5:15, 5:60] -= 70
    return pre.astype(np.uint8), np.clip(post, 0, 255).astype(np.uint8)


def test_jetted_mask_from_before_and_after() -> None:
    pre, post = photos()
    m = jetted_mask(post, pre)
    assert 0.9 < m.sum() / (60 * 120) < 1.1


def test_jetted_mask_from_the_after_photo_alone() -> None:
    _, post = photos()
    m = jetted_mask(post, None)
    assert 0.8 < m.sum() / (60 * 120) < 1.2


@pytest.mark.parametrize("k,flip", [(0, False), (1, False), (2, True), (3, True)])
def test_full_print_is_found_in_any_orientation(k: int, flip: bool) -> None:
    pre, post = photos(k=k, flip=flip)
    r = check_layer(post, slice_page(), photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM,
                    pre=pre)
    assert r["status"] == "ok", r
    assert r["coverage"] > 0.95 and r["overspray"] < 0.05
    assert r["verdict"] == "good" and r["streaks"] == []
    assert (r["orientation"]["rot90"], r["orientation"]["flip"]) == (k, flip) or r["iou"] > 0.95


def test_dead_nozzle_streak_is_located_across_the_scan() -> None:
    pre, post = photos(missing_rows=(100, 106), k=1)  # 0.6 mm wide gap at 10.0-10.6 mm
    r = check_layer(post, slice_page(), photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM,
                    pre=pre, dpi=DPI)
    assert len(r["streaks"]) == 1, r["streaks"]
    s = r["streaks"][0]
    assert 9.4 <= s["y_mm"] <= 10.4 and 0.2 <= s["width_mm"] <= 1.2
    assert s["job_px"][0] <= 106 and s["job_px"][1] >= 100
    assert r["verdict"] in ("check", "bad")


def test_swaths_report_their_own_coverage() -> None:
    pre, post = photos(weak_rows=(100, 140))
    swaths = [{"YPrintPosition": y, "IsReverse": i % 2 == 1, "SwathPrinted": True}
              for i, y in enumerate((0, 50, 100, 150, 200))]
    r = check_layer(post, slice_page(), photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM,
                    pre=pre, swaths=swaths, dpi=DPI)
    cov = {s["index"]: s for s in r["swaths"]}  # 1-based, rows [50*(i-1), 50*i)
    assert cov[3]["coverage"] < 0.8 and cov[3]["flag"] == "low"  # rows 100-150: the weak band
    assert cov[2]["coverage"] > 0.9 and cov[2]["flag"] is None
    assert cov[1]["expected"] is True  # part rows 40-50
    assert cov[5]["expected"] is False and cov[5]["coverage"] is None  # past the part
    assert cov[1]["printed_by_meteor"] is True


def test_overspray_outside_the_part() -> None:
    pre, post = photos(overspray=True)
    r = check_layer(post, slice_page(), photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM,
                    pre=pre)
    assert r["overspray"] > 0.05


def test_no_visible_binder_is_reported_not_called_a_failed_layer() -> None:
    # Real runs (E:\vpi-runs, 2026-09) show no binder at all in the photos: that must not read as
    # "under-printed" on every layer.
    pre, _ = photos()
    r = check_layer(pre.copy(), slice_page(), photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM,
                    pre=pre)
    assert r["status"] == "not_visible" and "binder" in r["message"]
    assert "verdict" not in r


def test_grey_level_pages_count_every_ink_level() -> None:
    # A real 4-bit, 8-grey-level page loads as 255 - k*17: full ink (k=7) = 136, lightest = 238.
    page = slice_page()
    page[page == 0] = 136
    page[40:60, 30:270] = 238  # a band of the lightest drops
    pre, post = photos()
    r = check_layer(post, page, photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM, pre=pre)
    assert r["status"] == "ok" and r["coverage"] > 0.95


def test_empty_slice_is_skipped() -> None:
    pre, post = photos()
    r = check_layer(post, np.full((50, 50), 255, np.uint8), photo_mm_per_px=PHOTO_MM,
                    page_mm_per_px=PAGE_MM, pre=pre)
    assert r["status"] == "empty_layer"


def test_swath_bands_from_meteor_positions() -> None:
    bands = swath_bands([{"yprintposition": 0}, {"yprintposition": 50},
                         {"yprintposition": "100"}], dpi=DPI)
    assert [(b["y0_mm"], b["y1_mm"]) for b in bands] == [(0.0, 5.0), (5.0, 10.0), (10.0, 15.0)]


def test_overlay_is_a_png() -> None:
    pre, post = photos(missing_rows=(100, 106))
    r = check_layer(post, slice_page(), photo_mm_per_px=PHOTO_MM, page_mm_per_px=PAGE_MM,
                    pre=pre, keep_arrays=True)
    png = overlay_png(r)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# ------------------------------------------------------------------------------ through the API

RUN = "20261209_120000_print-check"


def make_run(tmp: Path, with_pre: bool = True, calibrated: bool = True) -> Path:
    """A recorded run: layer 5 (= CAD layer 1) with registered pre/post jetting photos."""
    run = tmp / "exp" / RUN
    lay = run / "vision" / "layer_0005"
    lay.mkdir(parents=True)
    pre, post = photos(missing_rows=(100, 106), k=1)
    records = []
    for stage, img in (("pre_jet", pre), ("post_jet", post)):
        if stage == "pre_jet" and not with_pre:
            continue
        cv2.imwrite(str(lay / f"{stage}.webp"), img, [cv2.IMWRITE_WEBP_QUALITY, 101])
        side = {"layer": 5, "cad_layer": 1, "stage": stage}
        if calibrated:
            side["registered_space"] = {"mm_per_px": PHOTO_MM, "bed_extent_mm": [0, 0, 60, 52]}
        (lay / f"{stage}.json").write_text(json.dumps(side))
        records.append({"layer": 5, "cad_layer": 1, "stage": stage,
                        "registered": f"vision/layer_0005/{stage}.webp"})
    (run / "vision" / "manifest.json").write_text(json.dumps(records))
    return run


def make_job(tmp: Path) -> None:
    job = tmp / "jobs" / "part1"
    job.mkdir(parents=True)
    (job / "job_info.json").write_text(json.dumps({"layer_count": 1, "dpi": 254,
                                                   "bbox_mm": {"x_mm": 30, "y_mm": 20,
                                                               "z_mm": 0.1}}))
    Image.fromarray(slice_page()).save(job / "part1_Page1_Clr1.tif")


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    make_job(tmp_path)
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
                     jobs_roots=[tmp_path / "jobs"])
    with TestClient(app) as c:
        yield c


def test_api_checks_a_recorded_layer(api: TestClient, tmp_path: Path) -> None:
    run = make_run(tmp_path)
    r = api.get(f"/api/analysis/{RUN}/print-check", params={"layer": 5, "folder": "part1"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ok" and d["cad_layer"] == 1 and d["used_pre_jet"] is True
    assert d["has_swaths"] is False and len(d["streaks"]) == 1
    (run / "meteor").mkdir()
    (run / "meteor" / "swaths_cad_0001.json").write_text(json.dumps(
        {"swaths": [{"YPrintPosition": y, "SwathPrinted": True} for y in (0, 100)]}))
    d = api.get(f"/api/analysis/{RUN}/print-check", params={"layer": 5, "folder": "part1"}).json()
    assert d["has_swaths"] is True and [s["index"] for s in d["swaths"]] == [1, 2]
    png = api.get(f"/api/analysis/{RUN}/print-check.png", params={"layer": 5, "folder": "part1"})
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    summ = api.get(f"/api/analysis/{RUN}/print-check-summary", params={"folder": "part1"}).json()
    assert [(x["layer"], x["streaks"]) for x in summ["layers"]] == [(5, 1)]


def test_api_reports_missing_photo_and_calibration(api: TestClient, tmp_path: Path) -> None:
    make_run(tmp_path, calibrated=False)
    q = {"folder": "part1"}
    assert api.get(f"/api/analysis/{RUN}/print-check", params={**q, "layer": 9}
                   ).json()["status"] == "no_capture"
    assert api.get(f"/api/analysis/{RUN}/print-check", params={**q, "layer": 5}
                   ).json()["status"] == "no_calibration"
    assert api.get(f"/api/analysis/{RUN}/print-check", params={"layer": 5, "folder": "nope"}
                   ).status_code in (200, 404)


# ------------------------------------------------------------------- swaths saved during a print
def test_swaths_are_recorded_after_each_confirmed_layer() -> None:
    from vention_printer_interface.control.meteor_service import MeteorService

    class Client:
        host = "localhost"

        def swath_details(self, jobid: str) -> dict:
            if jobid == "boom":
                raise OSError("Meteor gone")
            return {"swathsRequired": "2", "swaths": [{"YPrintPosition": 0}]}

    svc = MeteorService(Client(), snapshot_fn=dict, plan_fn=lambda: None,  # type: ignore[arg-type]
                        job_fn=lambda: None)
    got: list[tuple[int, dict]] = []
    svc.swath_sink = lambda layer, data: got.append((layer, data))
    svc.adapter.jobid = "job-1"
    svc._record_swaths(3)
    assert got == [(3, {"swathsRequired": "2", "swaths": [{"YPrintPosition": 0}]})]
    svc.adapter.jobid = "boom"
    svc._record_swaths(4)  # logged, never raised: a print must not fault on bookkeeping
    assert len(got) == 1
