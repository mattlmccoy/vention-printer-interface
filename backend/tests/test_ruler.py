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


def test_value_columns_put_zero_85_mm_from_the_page_start() -> None:
    assert ruler.value_column(0) == round(85 * PX)
    assert ruler.value_column(-80) == round(5 * PX)
    assert ruler.value_column(80) == round(165 * PX)


def test_levels_size_and_inks() -> None:
    a = ruler.ruler_levels()
    assert a.shape == (round(60 * PX), round(177 * PX))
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
        assert im.size == (round(177 * PX), round(60 * PX)) and im.info["dpi"] == (720, 720)
    meta = json.loads((d / "ruler.json").read_text())
    assert meta["zero_offset_mm"] == 85.0 and meta["min"] == -80 and meta["max"] == 80


def test_image_x_puts_zero_at_the_predicted_center() -> None:
    assert ruler.ruler_image_x_true(300.0, 99.2) == pytest.approx(300.0 + 49.6 - 85.0)


def test_measured_part_x_from_the_center_tick() -> None:
    # tick +3 at the cylinder center: the page start is 88 mm before it, i.e. 38.4 mm before the
    # cylinder's leading edge
    assert ruler.measured_part_x(99.2, 3.0) == pytest.approx(-38.4)


@pytest.mark.parametrize("value", [-12.0, 0.0, 3.0])
def test_round_trip_through_from_reference(value: float) -> None:
    true_edge = 300.0
    ix = ruler.ruler_image_x_true(true_edge, 99.2)
    # the real edge is `value` mm further than predicted when the center reads +value
    saved = pl.from_reference(ix, ruler.measured_part_x(99.2, value))
    assert saved == pytest.approx(true_edge + value)


def test_the_last_label_stays_on_the_page() -> None:
    a = ruler.ruler_levels()
    assert a[:, -_margin:].max() == 0  # "+80" isn't cut off at the page edge


_margin = round(1 * PX)
