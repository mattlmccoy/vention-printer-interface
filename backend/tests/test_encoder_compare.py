"""Encoder vs gantry analysis against simulated prints with known faults."""

from __future__ import annotations

import numpy as np
import pytest
from encoder_sim import simulate

from vention_printer_interface.analysis.encoder_compare import (
    NOMINAL_MM_PER_PX,
    EncoderSeries,
    compare,
    encoder_from_rows,
    gantry_from_rows,
    meteor_ratio_suggestion,
)


def test_clean_axis_reads_nominal_scale_no_lag() -> None:
    s = simulate()
    r = compare(s.enc, s.gan)
    m = r["summary"]
    assert r["status"] == "ok" and r["epochs"] == 1
    assert abs(m["scale_ppm"]) < 20 and m["scale_fitted"]
    assert abs(m["lag_ms"]) < 5 and m["lag_fitted"]
    assert m["direction"] == "inverted"  # the simulated count falls as the gantry rises
    assert m["offsets_mm"]["0"] == pytest.approx(12.5, abs=0.05)
    assert m["rms_mm"] < 0.1


def test_scale_error_and_lag_are_recovered() -> None:
    s = simulate(scale_ppm=800, lag_s=0.08)
    m = compare(s.enc, s.gan)["summary"]
    assert m["scale_ppm"] == pytest.approx(800, abs=20)
    assert m["lag_ms"] == pytest.approx(80, abs=5)
    assert m["error_over_span_mm"] == pytest.approx(800e-6 * m["span_mm"], rel=0.05)


def test_slow_refresh_and_a_rezero_between_passes() -> None:
    s = simulate(scale_ppm=-300, lag_s=-0.05, enc_update_s=0.1, reset_at_pass=3)
    r = compare(s.enc, s.gan)
    m = r["summary"]
    assert r["epochs"] == 2
    assert r["update_dt_s"] == pytest.approx(0.1, abs=0.01)
    assert m["scale_ppm"] == pytest.approx(-300, abs=30)
    assert m["lag_ms"] == pytest.approx(-50, abs=8)
    jump = 5000 * abs(s.true_mm_per_px)
    assert m["offsets_mm"]["0"] - m["offsets_mm"]["1"] == pytest.approx(jump, abs=0.3)
    assert m["rms_mm"] < 0.15  # stale repeats are not interpolated as a staircase


def test_backlash_is_separated_from_lag() -> None:
    with_lash = compare(*_eg(simulate(backlash_mm=0.3, lag_s=0.05)))["summary"]
    without = compare(*_eg(simulate(lag_s=0.05)))["summary"]
    assert with_lash["backlash_fitted"]
    assert with_lash["backlash_mm"] == pytest.approx(0.3, abs=0.15)  # 0.1 mm gantry readout
    assert abs(without["backlash_mm"]) < 0.15
    assert with_lash["lag_ms"] == pytest.approx(50, abs=8)  # not absorbed into the lag


def test_belt_error_shows_along_the_axis() -> None:
    r = compare(*_eg(simulate(belt_error_mm=0.3, belt_period_mm=200)))
    med = [b["median_mm"] for b in r["error_by_position"]]
    assert max(med) - min(med) > 0.4
    assert r["summary"]["rms_mm"] > 0.15


def test_passes_speeds_and_accelerations() -> None:
    r = compare(*_eg(simulate(speed=100, acc=500, passes=6)))
    ps = r["passes"]
    assert len(ps) == 6
    assert [p["direction"] for p in ps] == [1, -1, 1, -1, 1, -1]
    for p in ps:
        assert p["cruise_enc_mm_s"] == pytest.approx(100, rel=0.02)
        assert p["cruise_gantry_mm_s"] == pytest.approx(100, rel=0.02)
        assert p["peak_accel_mm_s2"] == pytest.approx(500, rel=0.15)
        assert p["peak_decel_mm_s2"] == pytest.approx(500, rel=0.15)
        assert abs(p["end_mm"] - p["start_mm"]) == pytest.approx(800, abs=2)
    assert r["summary"]["peak_speed_mm_s"] == pytest.approx(100, rel=0.03)


def test_fire_frequency_matches_the_encoder_speed() -> None:
    ff = compare(*_eg(simulate()))["fire_frequency"]
    assert ff is not None and ff["ratio_median"] == pytest.approx(1.0, abs=0.005)
    assert compare(*_eg(simulate(freq=False)))["fire_frequency"] is None


def test_short_travel_keeps_nominal_scale() -> None:
    r = compare(*_eg(simulate(span=(100, 130))))
    m = r["summary"]
    assert not m["scale_fitted"]
    assert abs(m["mm_per_px"]) == pytest.approx(NOMINAL_MM_PER_PX)
    assert m["direction"] == "inverted"


def test_statuses() -> None:
    s = simulate()
    empty = EncoderSeries(*(np.array([]) for _ in range(4)))
    assert compare(empty, s.gan)["status"] == "no_encoder"
    assert compare(s.enc, gantry_from_rows([]))["status"] == "no_gantry"
    still = EncoderSeries(s.enc.t, np.zeros_like(s.enc.x), s.enc.freq, s.enc.pd)
    assert compare(still, s.gan)["status"] == "no_motion"
    later = EncoderSeries(s.enc.t + 10_000, s.enc.x, s.enc.freq, s.enc.pd)
    assert compare(later, s.gan)["status"] == "no_overlap"


def test_fixed_scale_from_a_calibration() -> None:
    s = simulate(scale_ppm=500)
    m = compare(s.enc, s.gan, scale=-NOMINAL_MM_PER_PX)["summary"]
    assert not m["scale_fitted"] and m["mm_per_px"] == -NOMINAL_MM_PER_PX
    assert m["rms_mm"] > 0.1  # the 500 ppm the fixed scale ignores shows up as residual


def test_rows_round_trip() -> None:
    enc = encoder_from_rows([
        {"host_timestamp_ns": "2000000000", "x_px": "5", "freq_hz": "", "pd_count": "1"},
        {"host_timestamp_ns": "1000000000", "x_px": "-3", "freq_hz": "10", "pd_count": ""},
        {"host_timestamp_ns": "bad", "x_px": "1"},
    ])
    assert enc.t.tolist() == [1.0, 2.0] and enc.x.tolist() == [-3.0, 5.0]
    assert np.isnan(enc.freq[1]) and np.isnan(enc.pd[0])
    gan = gantry_from_rows([{"host_timestamp_ns": "1000000000", "pos_3": "12.5", "vspeed_3": ""}])
    assert gan.pos.tolist() == [12.5] and np.isnan(gan.speed[0])


def test_meteor_ratio_suggestion() -> None:
    s = meteor_ratio_suggestion(NOMINAL_MM_PER_PX * (1 + 800e-6), 18, 635)
    sug = s["suggested"]
    assert sug["multiplier"] / sug["divider"] > 18 / 635  # more pixels per count
    assert abs(s["residual_ppm"]) < 20
    same = meteor_ratio_suggestion(-NOMINAL_MM_PER_PX, 18, 635)["suggested"]
    assert (same["multiplier"], same["divider"]) == (18, 635)


def _stepped() -> list[float]:
    """The sweep's pattern: full passes, then stops at the same places both ways."""
    inner = [210.0, 370.0, 530.0, 690.0]
    return [50.0, 850.0, 50.0, 850.0, 50.0, *inner, 850.0, *inner[::-1], 50.0]


def test_backlash_from_paired_stops_ignores_belt_error() -> None:
    m = compare(*_eg(simulate(points=_stepped(), backlash_mm=0.3, belt_error_mm=0.3,
                              lag_s=0.05)))["summary"]
    assert m["backlash_method"].startswith("paired stops at")
    assert m["backlash_mm"] == pytest.approx(0.3, abs=0.12)
    assert m["backlash_significant"]
    none = compare(*_eg(simulate(points=_stepped(), belt_error_mm=0.3, lag_s=0.05)))["summary"]
    assert abs(none["backlash_mm"]) < 0.12 and not none["backlash_significant"]


def test_scale_uncertainty_covers_the_truth() -> None:
    for ppm in (0, 800, -300):
        m = compare(*_eg(simulate(scale_ppm=ppm, enc_update_s=0.05, seed=abs(ppm) + 7)))["summary"]
        assert m["scale_se_ppm"] is not None and m["scale_se_ppm"] > 0
        assert abs(m["scale_ppm"] - ppm) <= 3 * m["scale_se_ppm"] + 10


def _eg(s):  # type: ignore[no-untyped-def]
    return s.enc, s.gan
