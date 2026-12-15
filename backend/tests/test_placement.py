"""Image placement: the Image X math, the calibration helpers, the stores, and finding where the PD
sensor fires from encoder data."""

from __future__ import annotations

from pathlib import Path

import pytest
from encoder_sim import simulate

from vention_printer_interface.analysis.encoder_compare import compare
from vention_printer_interface.control import placement as pl


def test_default_is_centred() -> None:
    assert pl.default_part_x(99.2, 30.0) == pytest.approx(34.6)


def test_fit_in_the_round_bore() -> None:
    assert pl.fit_problems(99.2, 30.0, 20.0, 34.6) == []
    assert "before the cylinder's leading edge" in pl.fit_problems(99.2, 30.0, 20.0, -1.0)[0]
    assert "past the cylinder's far edge" in pl.fit_problems(99.2, 30.0, 20.0, 80.0)[0]
    # fits along the scan but a corner pokes out of the circle near the edge
    corner = pl.fit_problems(99.2, 30.0, 60.0, 2.0)
    assert corner and "outside the round bore" in corner[0]


def test_image_x_with_and_without_scale_correction() -> None:
    a = pl.image_x(300.0, 34.6)
    assert a["true_mm"] == pytest.approx(334.6) and a["meteor_mm"] == pytest.approx(334.6)
    b = pl.image_x(300.0, 34.6, scale_ppm=600)
    # a pixel covers 600 ppm more travel, so Meteor is asked for slightly fewer millimetres
    assert b["meteor_mm"] == pytest.approx(334.6 / 1.0006)
    assert b["meteor_mm"] * (1 + 600e-6) == pytest.approx(b["true_mm"])


def test_calibration_helpers() -> None:
    # Image X 355 put the part's leading edge 40 mm in: the edge is 315 mm past the PD
    assert pl.from_reference(355.0, 40.0) == pytest.approx(315.0)
    assert pl.from_reference(355.0, 40.0, scale_ppm=1000) == pytest.approx(355.355 - 40.0)
    # a test print meant to start 10 mm in started 11.5 mm in: the edge is 1.5 mm nearer
    assert pl.from_test(315.0, 10.0, 11.5) == pytest.approx(313.5)
    assert pl.from_jog(495.0, 180.0) == pytest.approx(315.0)
    with pytest.raises(pl.PlacementError):
        pl.from_jog(100.0, 180.0)


def test_image_positions_round_trip() -> None:
    assert pl.parse_image_positions("355.00,0") == (355.0, "0")
    assert pl.parse_image_positions("12.5, 3.25") == (12.5, "3.25")
    assert pl.format_image_positions(334.567, "3.25") == "334.57,3.25"
    with pytest.raises(pl.PlacementError):
        pl.parse_image_positions("abc")


def test_stores(tmp_path: Path) -> None:
    g = pl.load_geometry(tmp_path)
    assert g["pd_to_edge_mm"] is None
    assert g["cylinder_diameter_mm"] == pl.DEFAULT_CYLINDER_DIAMETER_MM
    pl.save_geometry(tmp_path, pd_to_edge_mm=315.0, source="reference")
    pl.save_geometry(tmp_path, pd_gantry_mm=180.0, pd_gantry_source="run x")
    g = pl.load_geometry(tmp_path)
    assert g["pd_to_edge_mm"] == 315.0 and g["pd_gantry_mm"] == 180.0
    assert len(pl.geometry_history(tmp_path)) == 2
    assert pl.load_placement(tmp_path) == {"auto": False, "jobs": {}}
    pl.save_placement(tmp_path, {"auto": True, "jobs": {"jobA": 12.0}})
    assert pl.load_placement(tmp_path) == {"auto": True, "jobs": {"jobA": 12.0}}


def test_plan_for_job() -> None:
    geo = {"pd_to_edge_mm": 315.0, "cylinder_diameter_mm": 99.2}
    plc = {"auto": True, "jobs": {}}
    p = pl.plan_for_job(geo, plc, job_folder="cube", bbox_x_mm=30.0, bbox_y_mm=20.0, scale_ppm=0)
    assert p["centred"] and p["part_x_mm"] == pytest.approx(34.6) and not p["problems"]
    assert p["image_x"]["meteor_mm"] == pytest.approx(349.6)
    plc["jobs"]["cube"] = 10.0
    p = pl.plan_for_job(geo, plc, job_folder="cube", bbox_x_mm=30.0, bbox_y_mm=20.0, scale_ppm=0)
    assert not p["centred"] and p["image_x"]["true_mm"] == pytest.approx(325.0)
    none = pl.plan_for_job({"pd_to_edge_mm": None, "cylinder_diameter_mm": 99.2}, plc,
                           job_folder="cube", bbox_x_mm=30.0, bbox_y_mm=20.0, scale_ppm=0)
    assert "isn't measured" in none["problems"][0] and "image_x" not in none
    assert "no job" in pl.plan_for_job(geo, plc, job_folder=None, bbox_x_mm=None, bbox_y_mm=None,
                                       scale_ppm=0)["problems"][0]
    assert "bbox" in pl.plan_for_job(geo, plc, job_folder="x", bbox_x_mm=None, bbox_y_mm=None,
                                     scale_ppm=0)["problems"][0]


# ------------------------------------------------------------------------------ the PD sensor
def test_pd_position_narrows_with_passes() -> None:
    few = compare(*(lambda s: (s.enc, s.gan))(simulate(pd_at_mm=180.0, phase_jitter=True,
                                                         passes=4)))["pd"]["forward"]
    many = compare(*(lambda s: (s.enc, s.gan))(simulate(pd_at_mm=180.0, phase_jitter=True,
                                                          passes=60)))["pd"]["forward"]
    for f in (few, many):
        assert f["method"] == "overlap"
        assert f["lo_mm"] - 0.05 <= 180.0 <= f["hi_mm"] + 0.05  # the truth is inside
    assert many["n"] == 30 and many["uncertainty_mm"] <= few["uncertainty_mm"]
    assert many["position_mm"] == pytest.approx(180.0, abs=0.1)


def test_pd_position_with_slow_refresh_and_scale_error() -> None:
    f = compare(*(lambda s: (s.enc, s.gan))(simulate(
        pd_at_mm=180.0, phase_jitter=True, passes=60, enc_update_s=0.1, scale_ppm=600,
        lag_s=0.05)))["pd"]["forward"]
    assert f["position_mm"] == pytest.approx(180.0, abs=0.2)


def test_no_pd_counts_no_summary() -> None:
    r = compare(*(lambda s: (s.enc, s.gan))(simulate()))
    assert r["pd"] is None and r["pd_events"] == []


# ---------------------------------------------------------------------------- per bed layout
def test_flipped_layout_has_its_own_geometry(tmp_path: Path) -> None:
    pl.save_geometry(tmp_path, layout="flipped", pd_to_edge_mm=300.0, source="ruler")
    assert pl.load_geometry(tmp_path, "flipped")["pd_to_edge_mm"] == 300.0
    assert pl.load_geometry(tmp_path)["pd_to_edge_mm"] is None
    assert (tmp_path / "bed_geometry_flipped.json").is_file()
    assert not (tmp_path / "bed_geometry.json").exists()
    assert pl.geometry_history(tmp_path, layout="flipped")[0]["changes"]["pd_to_edge_mm"] == 300.0
    assert pl.geometry_history(tmp_path) == []


def test_standard_layout_keeps_the_existing_file(tmp_path: Path) -> None:
    pl.save_geometry(tmp_path, pd_to_edge_mm=310.0)
    assert (tmp_path / "bed_geometry.json").is_file()
    assert pl.load_geometry(tmp_path, "standard")["pd_to_edge_mm"] == 310.0


def test_unknown_layout_is_refused(tmp_path: Path) -> None:
    with pytest.raises(pl.PlacementError):
        pl.load_geometry(tmp_path, "sideways")
