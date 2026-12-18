"""Waveform inspector: what VPI can tell about a waveform slot without decrypting it.

Fixtures use made-up waveform ids (ZZ01, ...) — real waveform file names are confidential and
never go in this public repo.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from vention_printer_interface.meteor_remote.waveform import (
    WaveformSpecs,
    ink_ml,
    inspect_waveform,
    max_frequency_hz,
    overclock_message,
    parse_waveform_name,
)

PLT = """;---- palette file
[PaletteData]
HeadType = Xaar200X ;-- head type
;Data = 0,2,2,2,2,2,2,2 ;-- a lab comment line
Data = {data}
"""


def _wf(tmp_path: Path, name: str, data: str | None) -> Path:
    p = tmp_path / name
    p.write_text("00FF8125\n")
    if data is not None:
        p.with_suffix(".plt").write_text(PLT.format(data=data))
    return p


def test_xaar_formula_gives_the_sheet_frequencies() -> None:
    assert max_frequency_hz(220, 7) == pytest.approx(7102.27, abs=0.01)  # 7.10 kHz
    assert max_frequency_hz(200, 2) == pytest.approx(46875.0)
    assert max_frequency_hz(200, 3) == pytest.approx(23437.5)
    assert max_frequency_hz(None, 7) is None and max_frequency_hz(200, None) is None
    assert max_frequency_hz(200, 1) is None  # one level = no drop, no frequency


def test_waveform_name_gives_id_drop_size_and_levels() -> None:
    assert parse_waveform_name("ZZ01-Aquinox6-2LCB-TEST.txt") == {
        "id": "ZZ01", "drop_class": 6, "levels": 2}
    assert parse_waveform_name(r"C:\wf\zz02-aquinox12-7lcb.txt") == {
        "id": "ZZ02", "drop_class": 12, "levels": 7}
    assert parse_waveform_name("Sample_Waveform.txt") is None


def test_inspect_known_binary_waveform(tmp_path: Path) -> None:
    specs = WaveformSpecs({"head_drop_class": 6,
                           "waveforms": {"ZZ01": {"sclk_ns": 200, "source": "test table"}}})
    r = inspect_waveform(_wf(tmp_path, "ZZ01-Aquinox6-2LCB-TEST.txt", "1,0,0,0,0,0,0,0"), specs)
    assert r["id"] == "ZZ01" and r["levels"] == 2 and r["palette"] == [1, 0, 0, 0, 0, 0, 0, 0]
    assert r["sclk_ns"] == 200 and r["sclk_source"] == "test table"
    assert r["max_hz"] == pytest.approx(46875.0)
    assert r["subdrop_rate_hz"] == pytest.approx(46875.0)
    assert r["warnings"] == []


def test_inspect_seven_level_waveform_uses_palette_levels(tmp_path: Path) -> None:
    specs = WaveformSpecs({"waveforms": {"ZZ03": {"sclk_ns": 220}}})
    r = inspect_waveform(_wf(tmp_path, "ZZ03-Aquinox6-7LCB.txt", "6,5,4,3,2,1,0,0"), specs)
    assert r["levels"] == 7 and r["max_hz"] == pytest.approx(7102.27, abs=0.01)
    assert r["subdrop_rate_hz"] == pytest.approx(42613.6, abs=0.1)


def test_unknown_waveform_asks_for_its_clock(tmp_path: Path) -> None:
    r = inspect_waveform(_wf(tmp_path, "ZZ09-Aquinox6-3LCB.txt", "2,1,0,0,0,0,0,0"),
                         WaveformSpecs({}))
    assert r["max_hz"] is None and r["sclk_ns"] is None
    assert any("enter" in w.lower() for w in r["warnings"])


def test_operator_entered_ceiling_stands_in_for_an_unknown_clock(tmp_path: Path) -> None:
    specs = WaveformSpecs({"waveforms": {"ZZ09": {"max_hz": 12000, "source": "operator"}}})
    r = inspect_waveform(_wf(tmp_path, "ZZ09-Aquinox6-3LCB.txt", "2,1,0,0,0,0,0,0"), specs)
    assert r["max_hz"] == 12000 and r["sclk_ns"] is None


def test_wrong_drop_size_and_level_mismatch_are_flagged(tmp_path: Path) -> None:
    specs = WaveformSpecs({"head_drop_class": 6, "waveforms": {"ZZ02": {"sclk_ns": 200}}})
    r = inspect_waveform(_wf(tmp_path, "ZZ02-Aquinox12-7LCB.txt", "1,0,0,0,0,0,0,0"), specs)
    assert any("12 pL" in w for w in r["warnings"])  # made for the other head
    assert any("palette" in w for w in r["warnings"])  # name says 7 levels, palette 2
    assert r["levels"] == 2  # the palette is what the head is sent


def test_missing_file_is_reported_not_raised(tmp_path: Path) -> None:
    r = inspect_waveform(tmp_path / "ZZ01-Aquinox6-2LCB.txt", WaveformSpecs({}))
    assert r["found"] is False and r["max_hz"] is None


def test_overclock_message() -> None:
    assert overclock_message(7000, 7102.0) is None
    assert "overclocked" in (overclock_message(9000, 7102.0) or "")
    assert overclock_message(9000, None) is None  # unknown limit: no claim either way


def test_ink_estimate_per_burst() -> None:
    # 61,600 fires x 2000 nozzles x 6 pL x 1 sub-drop = 0.739 mL
    assert ink_ml(61_600, levels=2, drop_pl=6) == pytest.approx((0.739, 0.739), abs=0.001)
    # 7-level waveform: 1 to 6 sub-drops per fire
    lo, hi = ink_ml(9_800, levels=7, drop_pl=6)
    assert lo == pytest.approx(0.118, abs=0.001) and hi == pytest.approx(0.706, abs=0.001)


def test_specs_round_trip_and_reject_bad_values(tmp_path: Path) -> None:
    path = tmp_path / ".waveform_specs.json"
    s = WaveformSpecs.load(path)
    assert s.data == {}
    s.set_waveform("ZZ05", sclk_ns=210, source="sheet")
    s.save(path)
    assert WaveformSpecs.load(path).entry("ZZ05") == {"sclk_ns": 210, "source": "sheet"}
    with pytest.raises(ValueError):
        s.set_waveform("ZZ05", sclk_ns=5)  # not a real clock period
    with pytest.raises(ValueError):
        s.set_waveform("ZZ05", max_hz=500_000)
    path.write_text("{not json")
    assert WaveformSpecs.load(path).data == {}  # a broken file never takes the page down
