"""Nozzle-check ladder: a printable test job where every nozzle draws its own dash."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vention_printer_interface.analysis.nozzle_ladder import ladder_layout, write_ladder_job
from vention_printer_interface.api.app import create_app
from vention_printer_interface.jobs.store import load_job
from vention_printer_interface.jobs.tiff_writer import write_levels_tiff


def test_tiff_round_trips_through_pillow_as_whiteiszero(tmp_path: Path) -> None:
    levels = np.zeros((5, 7), np.uint8)
    levels[1, 2], levels[3, 6] = 7, 1
    p = tmp_path / "x_Page1_Clr1.tif"
    write_levels_tiff(p, levels, bpp=4, dpi=720)
    with Image.open(p) as im:
        assert im.size == (7, 5) and im.info["dpi"] == (720, 720)
        assert im.tag_v2[262] == 0 and im.tag_v2[258] == (4,)  # WhiteIsZero, 4 bpp
        a = np.asarray(im.convert("L"))
    assert a[0, 0] == 255 and a[1, 2] == 255 - 7 * 17 and a[3, 6] == 255 - 17


def test_tiff_rejects_levels_the_container_cannot_hold(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        write_levels_tiff(tmp_path / "x.tif", np.full((2, 2), 16, np.uint8), bpp=4, dpi=720)


def test_layout_gives_every_nozzle_one_dash() -> None:
    lay = ladder_layout(first=1, last=100, groups=16, dash_mm=2.0, gap_mm=1.0, bar_mm=1.5, dpi=720)
    dashes = lay["dashes"]
    assert [d["nozzle"] for d in dashes] == list(range(1, 101))
    by = {d["nozzle"]: d for d in dashes}
    assert by[1]["step"] == 0 and by[17]["step"] == 0 and by[2]["step"] == 1
    assert by[1]["row"] == 0 and by[100]["row"] == 99
    assert by[1]["x0"] == by[17]["x0"] and by[2]["x0"] > by[1]["x1"]  # steps don't overlap
    assert lay["height"] == 100 and lay["width"] > by[16]["x1"]


def test_ladder_job_loads_like_a_sliced_job(tmp_path: Path) -> None:
    d = write_ladder_job(tmp_path, first=101, last=400, groups=16)
    job = load_job(d)
    assert job.layer_count == 1 and job.dpi == 720 and job.bpp == 4 and len(job.pages) == 1
    info = json.loads((d / "job_info.json").read_text())
    assert info["generated_by"] == "VPI nozzle check" and info["kind"] == "nozzle_check"
    lay = json.loads((d / "nozzle_ladder.json").read_text())
    assert lay["first"] == 101 and lay["last"] == 400
    with Image.open(job.pages[0]) as im:
        a = np.asarray(im.convert("L"))
    # page rows are nozzles: the image starts at nozzle 101, so the image offset must be 100 rows
    assert lay["row_offset"] == 100 and a.shape[0] == 300
    d101 = next(x for x in lay["dashes"] if x["nozzle"] == 101)
    assert (a[d101["row"], d101["x0"]:d101["x1"]] < 250).all()  # its dash is inked
    assert (a[d101["row"] + 1, d101["x0"]:d101["x1"]] == 255).all()  # its neighbour's isn't there
    assert (a[:, : lay["bar_px"]] < 250).all()  # the start bar covers every nozzle


def test_bad_spans(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        write_ladder_job(tmp_path, first=0, last=10)
    with pytest.raises(ValueError):
        write_ladder_job(tmp_path, first=10, last=5)
    with pytest.raises(ValueError):
        write_ladder_job(tmp_path, first=1, last=2001)


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    (tmp_path / "jobs").mkdir()
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
                     jobs_roots=[tmp_path / "jobs"])
    with TestClient(app) as c:
        yield c


def test_api_creates_the_job_in_the_hot_folder(api: TestClient, tmp_path: Path) -> None:
    r = api.post("/api/nozzle-check/job", json={"first": 1, "last": 200, "groups": 16},
                 headers={"x-vpi-client": "1"})
    assert r.status_code == 200, r.text
    folder = r.json()["folder"]
    assert (tmp_path / "jobs" / folder / "nozzle_ladder.json").is_file()
    assert any(j["folder"] == folder for j in api.get("/api/jobs").json()["jobs"])
    lay = api.get(f"/api/nozzle-check/layout/{folder}").json()
    assert lay["groups"] == 16 and len(lay["dashes"]) == 200
    assert api.post("/api/nozzle-check/job", json={"first": 5, "last": 1},
                    headers={"x-vpi-client": "1"}).status_code == 400
