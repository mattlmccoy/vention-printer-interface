"""Diff map: amplified difference between two bed photos (stages of a layer, or layer to layer)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from vention_printer_interface.analysis.diff_map import change_score, diff_image, signed_diff
from vention_printer_interface.api.app import create_app

RUN = "20261209_130000_diff-demo"


def bed(seed: int, patch: tuple[int, int, int, int] | None = None, delta: float = 0.0
        ) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.clip(rng.normal(180, 3, (120, 200)), 0, 255)
    if patch:
        y0, y1, x0, x1 = patch
        img[y0:y1, x0:x1] += delta
    return np.clip(img, 0, 255).astype(np.uint8)


def test_signed_diff_sees_a_darkened_patch() -> None:
    a, b = bed(0), bed(1, (40, 80, 50, 120), -30)
    d = signed_diff(a, b, blur=5)
    assert d[60, 85] < -20 and abs(float(np.median(d))) < 2


def test_diff_image_is_mid_grey_where_nothing_changed() -> None:
    a = bed(0)
    img = diff_image(a, a.copy(), gain=4.0)
    assert img.dtype == np.uint8 and abs(int(np.median(img)) - 128) <= 1
    b = bed(0, (40, 80, 50, 120), -30)
    img = diff_image(a, b, gain=4.0)
    assert img[60, 85] < 30  # darker after -> dark on the map


def test_diff_image_scales_down_wide_photos() -> None:
    a = np.full((1080, 1920), 150, np.uint8)
    assert diff_image(a, a, max_w=960).shape == (540, 960)


def test_change_score_ranks_real_change_above_noise() -> None:
    quiet = change_score(bed(0), bed(1))
    busy = change_score(bed(0), bed(1, (20, 100, 20, 180), -25))
    assert busy["changed_frac"] > 0.3 > quiet["changed_frac"]
    assert busy["p99_abs"] > quiet["p99_abs"]
    assert set(quiet) == {"mean", "p1", "p99", "p99_abs", "changed_frac"}


def test_mismatched_sizes_are_resized_not_rejected() -> None:
    d = signed_diff(bed(0), cv2.resize(bed(1), (400, 240)))
    assert d.shape == (120, 200)


# ------------------------------------------------------------------------------ through the API
def make_run(tmp: Path) -> None:
    run = tmp / "exp" / RUN
    recs = []
    for layer in (3, 4, 5):
        lay = run / "vision" / f"layer_{layer:04d}"
        lay.mkdir(parents=True)
        for stage, img in (("post_jet", bed(layer)),
                           ("post_heat", bed(layer + 10, (40, 80, 50, 120),
                                             -30 if layer == 4 else 0))):
            cv2.imwrite(str(lay / f"{stage}.raw.webp"), img, [cv2.IMWRITE_WEBP_QUALITY, 101])
            recs.append({"layer": layer, "cad_layer": layer - 2, "stage": stage,
                         "registered": f"vision/layer_{layer:04d}/{stage}.raw.webp"})
    (run / "vision" / "manifest.json").write_text(json.dumps(recs))


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    make_run(tmp_path)
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05)
    with TestClient(app) as c:
        yield c


def test_diff_png_route(api: TestClient) -> None:
    r = api.get(f"/api/analysis/{RUN}/diff.png",
                params={"layer": 4, "stage": "post_heat", "ref_stage": "post_jet", "gain": 4})
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    r = api.get(f"/api/analysis/{RUN}/diff.png", params={"layer": 5, "stage": "post_jet",
                                                          "ref_layer": 4})
    assert r.status_code == 200
    assert api.get(f"/api/analysis/{RUN}/diff.png",
                   params={"layer": 9, "stage": "post_jet", "ref_layer": 8}).status_code == 404


def test_diff_scores_route(api: TestClient) -> None:
    d = api.get(f"/api/analysis/{RUN}/diff-scores",
                params={"stage": "post_heat", "ref_stage": "post_jet"}).json()
    assert d["stages"] == ["post_heat", "post_jet"]
    by = {x["layer"]: x for x in d["layers"]}
    assert set(by) == {3, 4, 5}
    assert by[4]["changed_frac"] > by[3]["changed_frac"]  # layer 4 has the darkened patch
    nxt = api.get(f"/api/analysis/{RUN}/diff-scores", params={"stage": "post_jet"}).json()
    assert [x["layer"] for x in nxt["layers"]] == [4, 5]  # vs the previous layer
    assert all(x["ref_layer"] == x["layer"] - 1 for x in nxt["layers"])
