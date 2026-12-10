"""Samples Meteor's encoder, and the printhead gantry beside it, for the live view and the run
record.

Every ``period_s`` (50 Hz) it reads ``FireFrequencyReq`` — encoder position in print pixels, the
fire frequency (Meteor's 1 s average) and the product-detect count — and the controller's latest
printhead-axis sample. Both go into a rolling buffer for the live view. While a run is recording,
encoder reads go to ``<run>/meteor/encoder.csv`` too: every change, plus a heartbeat once a second
while nothing changes, so a long idle stretch costs a line a second instead of fifty.

Reads only: nothing here moves or changes the machine. It reads Meteor only while the operator is
already connected to it (``ready``), so it never opens a connection or pops a dialog on its own, and
a failed read backs off for ``BACKOFF_S`` before trying again.
"""

from __future__ import annotations

import csv
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from vention_printer_interface.analysis.encoder_compare import (
    ENCODER_FIELDS,
    GANTRY_AXIS,
    NOMINAL_MM_PER_PX,
    EncoderSeries,
    GantrySeries,
    align,
    epoch_ids,
    kinematics,
    update_interval,
)

log = logging.getLogger(__name__)

PERIOD_S = 0.02
KEEP_S = 180.0
HEARTBEAT_S = 1.0
FLUSH_S = 0.5
BACKOFF_S = 2.0
LIVE_FIT_S = 60.0  # the live drift fit uses this much recent motion
LIVE_HISTORY_S = 20.0
LIVE_CACHE_S = 0.5
LIVE_POINTS = 200


def _num(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return math.nan
    return f if math.isfinite(f) else math.nan


class EncoderSampler:
    def __init__(
        self,
        read: Callable[[], dict[str, Any]],
        *,
        ready: Callable[[], bool],
        gantry: Callable[[], tuple[int, float, float | None] | None],
        run_dir: Callable[[], Path | None],
        calibration: Callable[[], dict[str, Any] | None] = lambda: None,
        period_s: float = PERIOD_S,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self._read = read
        self._ready = ready
        self._gantry = gantry
        self._run_dir = run_dir
        self._calibration = calibration
        self.period_s = period_s
        self._clock_ns = clock_ns
        n = int(KEEP_S / period_s) + 10
        self._enc: deque[tuple[float, float, float, float]] = deque(maxlen=n)
        self._gan: deque[tuple[float, float, float]] = deque(maxlen=n)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = "stopped"  # stopped | waiting (Meteor not connected) | sampling | error
        self.error: str | None = None
        self.reads = 0
        self._last_gan_ns: int | None = None
        # run-file writer
        self._file_dir: Path | None = None
        self._fh: Any = None
        self._writer: Any = None
        self._last_row: tuple[float, float, float] | None = None
        self._last_row_t = 0.0
        self._last_flush = 0.0
        self._live_cache: tuple[float, dict[str, Any]] | None = None
        self._cap_enc: list[tuple[float, float, float, float]] | None = None
        self._cap_gan: list[tuple[float, float, float]] | None = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="encoder-sampler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self._close_file()
        self.state = "stopped"

    def _run(self) -> None:
        next_t = time.monotonic()
        while not self._stop.is_set():
            wait = self.tick()
            next_t = max(next_t + self.period_s, time.monotonic()) if wait is None else \
                time.monotonic() + wait
            self._stop.wait(max(0.0, next_t - time.monotonic()))

    def tick(self) -> float | None:
        """One sample. Returns a back-off delay when it should not read again for a while."""
        if not self._ready():
            self.state = "waiting"
            self._close_file()
            return 0.5
        a = self._clock_ns()
        try:
            msg = self._read()
        except Exception as exc:  # noqa: BLE001 - any failure: report it, back off, carry on
            self.state, self.error = "error", str(exc)
            self._close_file()
            return BACKOFF_S
        b = self._clock_ns()
        t = (a + b) / 2e9  # the read happened somewhere in between
        x = _num(msg.get("scanningabsxcount"))
        if math.isnan(x):
            self.state, self.error = "error", f"no encoder position in {sorted(msg)}"
            return BACKOFF_S
        f, pd = _num(msg.get("frequency")), _num(msg.get("pdcount"))
        self.state, self.error = "sampling", None
        self.reads += 1
        g = None
        try:
            g = self._gantry()
        except Exception:  # noqa: BLE001 - the controller may be disconnected; encoder still counts
            g = None
        with self._lock:
            self._enc.append((t, x, f, pd))
            if self._cap_enc is not None:
                self._cap_enc.append((t, x, f, pd))
            if g is not None and g[0] != self._last_gan_ns and math.isfinite(g[1]):
                self._last_gan_ns = g[0]
                gs = (g[0] / 1e9, g[1], _num(g[2]))
                self._gan.append(gs)
                if self._cap_gan is not None:
                    self._cap_gan.append(gs)
        self._write(t, x, f, pd)
        return None

    # ------------------------------------------------------------------ run file
    def _close_file(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
        self._fh = self._writer = None
        self._file_dir = None
        self._last_row = None

    def _write(self, t: float, x: float, f: float, pd: float) -> None:
        try:
            rd = self._run_dir()
        except Exception:  # noqa: BLE001
            rd = None
        if rd != self._file_dir:
            self._close_file()
            if rd is not None:
                folder = Path(rd) / "meteor"
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    path = folder / "encoder.csv"
                    new = not path.exists() or path.stat().st_size == 0
                    self._fh = path.open("a", newline="")
                    self._writer = csv.writer(self._fh)
                    if new:
                        self._writer.writerow(ENCODER_FIELDS)
                    self._file_dir = rd
                except OSError as exc:
                    log.warning("encoder.csv: %s", exc)
                    self._close_file()
                    return
        if self._writer is None:
            return
        row = (x, f, pd)
        same = self._last_row is not None and all(
            (a == b) or (math.isnan(a) and math.isnan(b)) for a, b in zip(row, self._last_row,
                                                                          strict=True))
        if same and t - self._last_row_t < HEARTBEAT_S:
            return
        self._writer.writerow([int(round(t * 1e9)), _fmt(x), _fmt(f), _fmt(pd)])
        self._last_row, self._last_row_t = row, t
        if t - self._last_flush >= FLUSH_S:
            try:
                self._fh.flush()
            except OSError:
                pass
            self._last_flush = t

    # ------------------------------------------------------------------ data
    def begin_capture(self) -> None:
        """Keep every sample from now until ``end_capture`` (a calibration sweep), however long it
        takes; the rolling buffer only holds the last few minutes."""
        with self._lock:
            self._cap_enc, self._cap_gan = [], []

    def end_capture(self) -> tuple[EncoderSeries, GantrySeries]:
        with self._lock:
            enc, gan = self._cap_enc or [], self._cap_gan or []
            self._cap_enc = self._cap_gan = None
        return _arrays(enc, gan)

    def series(self, since_s: float | None = None) -> tuple[EncoderSeries, GantrySeries]:
        with self._lock:
            enc = list(self._enc)
            gan = list(self._gan)
        if since_s is not None and enc:
            t0 = enc[-1][0] - since_s
            enc = [r for r in enc if r[0] >= t0]
            gan = [r for r in gan if r[0] >= t0]
        return _arrays(enc, gan)

    def live(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._live_cache and now - self._live_cache[0] < LIVE_CACHE_S:
            return self._live_cache[1]
        out = self._live()
        self._live_cache = (now, out)
        return out

    def _live(self) -> dict[str, Any]:
        cal = self._calibration()
        enc, gan = self.series(LIVE_FIT_S)
        out: dict[str, Any] = {"state": self.state, "error": self.error,
                               "period_s": self.period_s, "calibration": cal, "now": time.time()}
        if len(enc) == 0:
            return out
        t_last = float(enc.t[-1])
        span = float(enc.t[-1] - enc.t[0]) if len(enc) > 1 else 0.0
        out["rate_hz"] = (len(enc) - 1) / span if span > 0 else None
        out["update_dt_s"] = update_interval(enc)
        scale = float(cal["mm_per_px"]) if cal and cal.get("mm_per_px") else None
        al = align(enc, gan, scale=scale) if len(gan) else None
        # signed mm per px: the calibration's, else this window's fit, else nominal with the
        # direction unknown (speeds then read along the encoder's own count)
        mmpp = scale if scale is not None else (al.mm_per_px if al is not None and al.lag_fitted
                                                else NOMINAL_MM_PER_PX)
        out["frame"] = ("calibrated" if scale is not None else
                        "live fit" if al is not None and al.lag_fitted else "encoder counts")
        x, f, pd = float(enc.x[-1]), float(enc.freq[-1]), float(enc.pd[-1])
        out["encoder"] = {
            "x_px": x, "freq_hz": None if math.isnan(f) else f,
            "pd_count": None if math.isnan(pd) else pd, "age_s": time.time() - t_last,
            "travel_mm": x * abs(mmpp), "epochs": int(epoch_ids(enc).max()) + 1,
            "fire_speed_mm_s": None if math.isnan(f) else f * abs(mmpp),
        }
        kin = kinematics(_tail(enc, 3.0))
        if kin is not None and kin.t.size:
            out["encoder"]["speed_mm_s"] = float(kin.speed_px_s[-1] * mmpp)
            out["encoder"]["accel_mm_s2"] = float(kin.accel_px_s2[-1] * mmpp)
            out["encoder"]["smoothing_s"] = kin.window_s
        if len(gan):
            out["gantry"] = {"axis": GANTRY_AXIS, "pos_mm": float(gan.pos[-1]),
                             "speed_mm_s": None if math.isnan(gan.speed[-1]) else
                             float(gan.speed[-1]), "age_s": time.time() - float(gan.t[-1])}
        if al is not None and al.lag_fitted:
            last = int(np.argmax(al.t))
            out["fit"] = {"mm_per_px": al.mm_per_px, "scale_ppm": al.scale_ppm,
                          "scale_fitted": al.scale_fitted, "lag_ms": al.lag_s * 1000,
                          "rms_mm": al.rms_mm, "p95_mm": al.p95_mm, "span_mm": al.span_mm,
                          "pairs": al.n, "drift_mm": float(al.resid[last]),
                          "backlash_mm": al.backlash_mm if al.backlash_fitted else None,
                          "window_s": LIVE_FIT_S}
            # the encoder in the gantry's millimetres, now
            ep = int(epoch_ids(enc)[-1])
            off = al.offsets_mm.get(ep)
            if off is not None:
                out["encoder"]["pos_mm"] = al.mm_per_px * x + off
        else:
            out["fit"] = None
            out["fit_reason"] = ("no gantry samples — connect the controller" if not len(gan)
                                 else "needs the gantry to move (a pass, or a jog) to line the "
                                      "two up")
        out["history"] = _history(enc, gan, al, mmpp, t_last)
        return out


def _arrays(enc: list[tuple[float, float, float, float]], gan: list[tuple[float, float, float]]
            ) -> tuple[EncoderSeries, GantrySeries]:
    e = np.array(enc, dtype=float).reshape(-1, 4)
    g = np.array(gan, dtype=float).reshape(-1, 3)
    return (EncoderSeries(e[:, 0], e[:, 1], e[:, 2], e[:, 3]),
            GantrySeries(g[:, 0], g[:, 1], g[:, 2]))


def _tail(enc: EncoderSeries, seconds: float) -> EncoderSeries:
    m = enc.t >= enc.t[-1] - seconds
    return EncoderSeries(enc.t[m], enc.x[m], enc.freq[m], enc.pd[m])


def _history(enc: EncoderSeries, gan: GantrySeries, al: Any, mmpp: float,
             t_last: float) -> dict[str, list[dict[str, float]]]:
    t0 = t_last - LIVE_HISTORY_S
    out: dict[str, list[dict[str, float]]] = {"encoder": [], "gantry": [], "residual": []}
    kin = kinematics(_tail(enc, LIVE_HISTORY_S))
    if kin is not None:
        idx = np.unique(np.linspace(0, kin.t.size - 1, min(kin.t.size, LIVE_POINTS)).astype(int))
        out["encoder"] = [{"t": float(kin.t[i] - t_last), "v": float(kin.speed_px_s[i] * mmpp)}
                          for i in idx if kin.t[i] >= t0]
    lag = al.lag_s if al is not None else 0.0
    out["gantry"] = [{"t": float(t - lag - t_last), "v": float(v)}
                     for t, v in zip(gan.t, gan.speed, strict=True)
                     if t - lag >= t0 and math.isfinite(v)]
    if al is not None:
        out["residual"] = [{"t": float(t - al.lag_s - t_last), "mm": float(r)}
                           for t, r in zip(al.t, al.resid, strict=True) if t - al.lag_s >= t0]
    return out


def _fmt(v: float) -> str:
    if math.isnan(v):
        return ""
    return str(int(v)) if v == int(v) else repr(v)


def gantry_from_snapshot(snapshot: dict[str, Any], axis: int = GANTRY_AXIS
                         ) -> tuple[int, float, float | None] | None:
    """(host_timestamp_ns, position mm, speed mm/s) of the printhead axis from a controller
    snapshot — only when the axis is referenced, since an unreferenced position isn't true."""
    tel = snapshot.get("telemetry") or {}
    ts = tel.get("pos_timestamp_ns") or tel.get("host_timestamp_ns")
    pos = (tel.get("positions") or {}).get(str(axis))
    if ts is None or pos is None or (tel.get("referenced") or {}).get(str(axis)) is not True:
        return None
    spd = (tel.get("actual_speed") or {}).get(str(axis))
    return int(ts), float(pos), None if spd is None else float(spd)
