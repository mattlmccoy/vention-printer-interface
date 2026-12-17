"""Runs list cost (lab PC slow, 2026-12-17): a run's duration needs only the first and last
telemetry timestamps, not a parse of every row of a 10 Hz log."""

from __future__ import annotations

from pathlib import Path

import pytest

from vention_printer_interface.recording import recorder
from vention_printer_interface.recording.recorder import _telemetry_duration_s


def _write(run: Path, rows: list[str]) -> None:
    run.mkdir()
    (run / "telemetry.csv").write_text(
        "host_timestamp_ns,controller_state,pos_1\n" + "".join(r + "\n" for r in rows))


def test_duration_from_first_and_last_rows(tmp_path: Path) -> None:
    rows = [f"{1_000_000_000 + i * 100_000_000},connected,{i}" for i in range(50_000)]
    _write(tmp_path / "r", rows)
    assert _telemetry_duration_s(tmp_path / "r") == pytest.approx(4999.9)


def test_duration_unknown_for_fewer_than_two_rows_or_no_file(tmp_path: Path) -> None:
    _write(tmp_path / "one", ["1000000000,connected,0"])
    assert _telemetry_duration_s(tmp_path / "one") is None
    assert _telemetry_duration_s(tmp_path / "missing") is None


def test_duration_does_not_parse_every_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [f"{1_000_000_000 + i * 100_000_000},connected,{i}" for i in range(50_000)]
    _write(tmp_path / "r", rows)
    calls = {"n": 0}
    real = recorder._to_float

    def counting(v: object) -> float | None:
        calls["n"] += 1
        return real(v)

    monkeypatch.setattr(recorder, "_to_float", counting)
    _telemetry_duration_s(tmp_path / "r")
    assert calls["n"] <= 4
