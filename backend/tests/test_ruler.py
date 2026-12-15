"""Placement ruler: a paper-mode test job with numbered ticks, and the math that turns the tick in
the cylinder's middle into the saved placement."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from vention_printer_interface.control import placement as pl
from vention_printer_interface.control import ruler
from vention_printer_interface.jobs.store import JobStore

PX = 720 / 25.4


W_PX = round(184 * PX)


def test_zero_sits_at_the_page_middle_so_a_reversed_print_reads_the_same() -> None:
    # the machine prints pages reversed (upside down); with 0 in the exact middle the tick read at
    # the cylinder's center means the same distance from the first printed column either way
    assert ruler.ZERO_OFFSET_MM == ruler.PAGE_MM[0] / 2
    for v in (-80, -37, 0, 55, 80):
        assert abs(ruler.value_column(v) + ruler.value_column(-v) - (W_PX - 1)) <= 1


def test_the_drawing_is_turned_upside_down_for_the_machine() -> None:
    # stored rotated 180 deg so it prints right way up: -80 at the stored right, +80 at the left,
    # and each label to the stored LEFT of its line (it reads to the right once printed)
    assert ruler.value_column(80) < ruler.value_column(-80)
    a = ruler.ruler_levels()
    h, c = a.shape[0], ruler.value_column(80)
    band = a[h // 4: 3 * h // 4]
    assert band[:, c - 150: c - 5].max() == 7
    assert band[:, c + 5: c + 40].max() == 0


def test_levels_size_and_inks() -> None:
    a = ruler.ruler_levels()
    assert a.shape == (round(60 * PX), W_PX)
    assert set(np.unique(a).tolist()) <= {0, 7}


def test_ten_mm_lines_run_the_full_height_and_one_mm_ticks_only_at_the_edges() -> None:
    a = ruler.ruler_levels()
    h = a.shape[0]
    zero = ruler.value_column(0)
    assert (a[:, zero] == 7).sum() > 0.9 * h  # labels may sit beside it, the line runs through
    one = ruler.value_column(1)
    assert a[2, one] == 7 and a[h - 3, one] == 7
    assert a[h // 2, one] == 0


def test_write_ruler_job_is_a_one_layer_job(tmp_path: Path) -> None:
    d = ruler.write_ruler_job(tmp_path)
    info = json.loads((d / "job_info.json").read_text())
    assert info["kind"] == "placement_ruler" and info["layer_count"] == 1
    job = next(j for j in JobStore([tmp_path]).scan() if j.dir == d)
    assert job.layer_count == 1 and len(job.pages) == 1
    with Image.open(job.pages[0]) as im:
        assert im.size == (W_PX, round(60 * PX)) and im.info["dpi"] == (720, 720)
    meta = json.loads((d / "ruler.json").read_text())
    assert meta["zero_offset_mm"] == 92.0 and meta["min"] == -80 and meta["max"] == 80


def test_image_x_puts_zero_at_the_predicted_center() -> None:
    assert ruler.ruler_image_x_true(300.0, 99.2) == pytest.approx(300.0 + 49.6 - 92.0)


def test_measured_part_x_from_the_center_tick() -> None:
    # tick +3 at the cylinder center: the page start is 95 mm before it, i.e. 45.4 mm before the
    # cylinder's leading edge
    assert ruler.measured_part_x(99.2, 3.0) == pytest.approx(-45.4)


@pytest.mark.parametrize("value", [-12.0, 0.0, 3.0])
def test_round_trip_through_from_reference(value: float) -> None:
    true_edge = 300.0
    ix = ruler.ruler_image_x_true(true_edge, 99.2)
    # the real edge is `value` mm further than predicted when the center reads +value
    saved = pl.from_reference(ix, ruler.measured_part_x(99.2, value))
    assert saved == pytest.approx(true_edge + value)


def test_the_labels_stay_on_the_page() -> None:
    a = ruler.ruler_levels()
    assert a[:, :_margin].max() == 0 and a[:, -_margin:].max() == 0  # "+80" isn't cut off


_margin = round(1 * PX)


def test_the_ruler_job_is_reused_while_its_revision_is_current(tmp_path: Path) -> None:
    a = ruler.write_ruler_job(tmp_path)
    page = next(a.glob("*.tif"))
    stamp = page.stat().st_mtime_ns
    b = ruler.write_ruler_job(tmp_path)
    assert b == a and next(b.glob("*.tif")).stat().st_mtime_ns == stamp  # not rewritten
    # the name carries the revision: never the plain "PLACEMENTRULER" MetPrint saw duplicated
    assert page.name.split("_Page")[0] == f"PLACEMENTRULER_R{ruler.RULER_REV}"
    assert len([d for d in tmp_path.iterdir() if d.is_dir()]) == 1


def test_an_old_revision_is_replaced_and_other_jobs_left_alone(tmp_path: Path) -> None:
    old = tmp_path / "20261215_124320_PLACEMENTRULER"  # a 0.56-0.62 ruler: no revision recorded
    old.mkdir()
    (old / "job_info.json").write_text(json.dumps({"kind": "placement_ruler", "layer_count": 1}))
    (old / "PLACEMENTRULER_Page1_Clr1.tif").write_bytes(b"x")
    job = tmp_path / "20261215_000000_SOMEPART"
    job.mkdir()
    (job / "job_info.json").write_text(json.dumps({"kind": "sliced", "layer_count": 1}))
    new = ruler.write_ruler_job(tmp_path)
    assert new.exists() and not old.exists() and job.exists()
    assert json.loads((new / "job_info.json").read_text())["ruler_rev"] == ruler.RULER_REV
