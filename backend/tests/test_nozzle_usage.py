"""Nozzle coverage: which head nozzles each layer uses, and where dead nozzles hit the part."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from vention_printer_interface.analysis.nozzle_usage import (
    image_offset_px,
    ink_rows,
    job_usage,
    parse_missing,
    to_ranges,
    usage_map_png,
)
from vention_printer_interface.api.app import create_app
from vention_printer_interface.jobs.store import load_job


def page(h: int = 300, w: int = 200, rows: tuple[int, int] = (50, 150), level: int = 7
         ) -> np.ndarray:
    """A WhiteIsZero page as Pillow loads it: ink level k -> 255 - 17k."""
    a = np.full((h, w), 255, np.uint8)
    a[rows[0]:rows[1], 40:160] = 255 - 17 * level
    return a


def write_job(root: Path, name: str, pages: list[np.ndarray], dpi: int = 720) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "job_info.json").write_text(json.dumps({"layer_count": len(pages), "dpi": dpi, "bpp": 4,
                                                 "grey_levels": 8, "height_mm": 0.1 * len(pages)}))
    for i, p in enumerate(pages, 1):
        Image.fromarray(p).save(d / f"{name}_Page{i}_Clr1.tif")
    return d


def test_ink_rows_counts_every_ink_level() -> None:
    a = page(level=1)  # the lightest drop: 238
    r = ink_rows(a)
    assert r.shape == (300,) and r[100] == 120 and r[10] == 0 and int((r > 0).sum()) == 100


def test_ranges() -> None:
    assert to_ranges([3, 4, 5, 9, 11, 12]) == [[3, 5], [9, 9], [11, 12]]
    assert to_ranges([]) == []


def test_parse_missing_and_image_offset() -> None:
    assert parse_missing("1:50, 1:52,2:7,junk,0:3") == [(1, 50), (1, 52), (2, 7)]
    assert parse_missing({"1": "1:50"}) == [(1, 50)]  # GetCalibration's {"plane": "list"}
    assert image_offset_px("355.00,0", 720) == 0
    assert image_offset_px("355.00,2.54", 720) == 72
    assert image_offset_px(None, 720) == 0


def test_job_usage_maps_rows_to_nozzles(tmp_path: Path) -> None:
    pages = [page(rows=(50, 150)), page(rows=(100, 120)), page(rows=(0, 0))]
    d = write_job(tmp_path, "part", pages)
    u = job_usage(load_job(d), nozzles=2000, missing=[(1, 51), (1, 130), (1, 1999)])
    assert u["nozzles_per_head"] == 2000 and u["swaths_needed"] == 1
    by = {x["layer"]: x for x in u["layers"]}
    assert (by[1]["first_nozzle"], by[1]["last_nozzle"], by[1]["nozzles_used"]) == (51, 150, 100)
    assert (by[2]["first_nozzle"], by[2]["last_nozzle"]) == (101, 120)
    assert by[3]["nozzles_used"] == 0 and by[3]["first_nozzle"] is None
    assert u["used_span"] == [51, 150]
    miss = {m["nozzle"]: m for m in u["missing"]}
    assert miss[51]["layers"] == [[1, 1]] and miss[51]["hits_part"] is True
    assert miss[130]["layers"] == [[1, 1]]  # layer 2 only uses 101-120
    assert miss[1999]["hits_part"] is False and miss[1999]["layers"] == []
    assert u["per_nozzle_layers"][50] == 1 and u["per_nozzle_layers"][110] == 2  # 0-based index


def test_image_offset_shifts_nozzles(tmp_path: Path) -> None:
    d = write_job(tmp_path, "part", [page(rows=(50, 150))])
    u = job_usage(load_job(d), nozzles=2000, y_offset_px=10)
    assert u["layers"][0]["first_nozzle"] == 61


def test_a_part_taller_than_the_head_needs_more_swaths(tmp_path: Path) -> None:
    d = write_job(tmp_path, "wide", [page(h=300, rows=(0, 260))])
    u = job_usage(load_job(d), nozzles=100)
    assert u["swaths_needed"] == 3 and u["layers"][0]["last_nozzle"] == 260
    assert u["beyond_one_swath"] is True


def test_usage_map_png(tmp_path: Path) -> None:
    d = write_job(tmp_path, "part", [page(rows=(50, 150)), page(rows=(100, 120))])
    u = job_usage(load_job(d), nozzles=2000, missing=[(1, 60)], keep_arrays=True)
    png = usage_map_png(u)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# ------------------------------------------------------------------------------ through the API
@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    write_job(tmp_path / "jobs", "part", [page(rows=(50, 150)), page(rows=(100, 120))])
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
                     jobs_roots=[tmp_path / "jobs"])
    with TestClient(app) as c:
        yield c


def test_api_nozzle_usage(api: TestClient) -> None:
    r = api.get("/api/jobs/by-folder/part/nozzle-usage", params={"missing": "1:60,1:500"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["used_span"] == [51, 150] and d["missing_source"] == "query"
    assert [m["nozzle"] for m in d["missing"] if m["hits_part"]] == [60]
    png = api.get("/api/jobs/by-folder/part/nozzle-usage.png", params={"missing": "1:60"})
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert api.get("/api/jobs/by-folder/nope/nozzle-usage").status_code == 404
