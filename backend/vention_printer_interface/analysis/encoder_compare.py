"""Meteor's encoder against MachineMotion's printhead gantry: position, speed, acceleration.

Two independent views of the same motion:

* **Encoder** — Meteor's ``FireFrequencyAck.scanningabsxcount``: the print clock's encoder position
  in print pixels (the cfg's ``[Encoder] Multiplier/Divider`` turn encoder counts into 720 dpi
  pixels, nominally 25.4/720 mm each), sampled by VPI with host timestamps
  (``<run>/meteor/encoder.csv``).
* **Gantry** — MachineMotion's printhead axis (axis 3): reported position and measured speed, polled
  into ``telemetry.csv`` (``pos_3``, ``vspeed_3``).

``align`` fits ``gantry_mm = a * encoder_px + b[epoch]`` with a host-time lag ``tau`` (the gantry
sample at host time t matches the encoder at t - tau). ``a`` is the measured mm per pixel (its
deviation from nominal is a scale error between the two), ``b`` is the zero offset, one per *epoch*
(the encoder count can be re-zeroed between jobs; a jump no motion could explain starts a new
epoch),
and ``tau`` absorbs the two polls' different latencies. What is left over — the residual — is real
disagreement: slip, belt/rack error, backlash, or a loose encoder.

Nothing here talks to a machine; the report only reads recorded samples.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

NOMINAL_MM_PER_PX = 25.4 / 720  # one 720 dpi print pixel
GANTRY_AXIS = 3  # Printhead Gantry
MAX_SPEED_MM_S = 1500.0  # faster than the gantry can move: a bigger jump is a re-zero, not motion
RESET_MARGIN_MM = 2.0
MAX_GAP_S = 0.5  # never interpolate the encoder across a gap longer than this
MOVING_MM_S = 2.0  # slower than this counts as stopped
LAGS_S = np.round(np.arange(-0.5, 0.5001, 0.005), 6)
MIN_SPAN_MM = 50.0  # travel needed before the scale is fitted (else nominal is assumed)
MIN_PAIRS = 20
MIN_MOVING_PAIRS = 10  # moving samples needed before the lag is fitted (else 0 is assumed)
HOLD_STEP_S = 0.2  # through a stop, keep one encoder read this often
GRID_DT_S = 0.01  # the encoder is resampled onto this grid for speed and acceleration
POSITION_BIN_MM = 10.0
MAX_POINTS = 600  # per chart series


# ---------------------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class EncoderSeries:
    t: np.ndarray  # host time, s (epoch)
    x: np.ndarray  # encoder position, print px
    freq: np.ndarray  # fire frequency, Hz (Meteor's 1 s average), NaN when unknown
    pd: np.ndarray  # product-detect count, NaN when unknown

    def __len__(self) -> int:
        return int(self.t.size)


@dataclass(frozen=True)
class GantrySeries:
    t: np.ndarray  # host time, s (epoch)
    pos: np.ndarray  # reported position, mm
    speed: np.ndarray  # reported (measured) speed, mm/s, NaN when not reported

    def __len__(self) -> int:
        return int(self.t.size)


def _f(v: Any) -> float:
    try:
        return float(v) if v not in (None, "") else math.nan
    except (TypeError, ValueError):
        return math.nan


ENCODER_FIELDS = ["host_timestamp_ns", "x_px", "freq_hz", "pd_count"]


def encoder_from_rows(rows: list[dict[str, Any]]) -> EncoderSeries:
    pts = [(_f(r.get("host_timestamp_ns")) / 1e9, _f(r.get("x_px")), _f(r.get("freq_hz")),
            _f(r.get("pd_count"))) for r in rows]
    pts = [p for p in pts if math.isfinite(p[0]) and math.isfinite(p[1])]
    pts.sort(key=lambda p: p[0])
    a = np.array(pts, dtype=float).reshape(-1, 4)
    return EncoderSeries(a[:, 0], a[:, 1], a[:, 2], a[:, 3])


def gantry_from_rows(rows: list[dict[str, Any]], axis: int = GANTRY_AXIS) -> GantrySeries:
    """Gantry samples from telemetry rows, timed by when the position was read
    (``pos_timestamp_ns``) where the run recorded it, else by the end of the poll."""
    def ts(r: dict[str, Any]) -> float:
        v = _f(r.get("pos_timestamp_ns"))
        return v if math.isfinite(v) else _f(r.get("host_timestamp_ns"))

    pts = [(ts(r) / 1e9, _f(r.get(f"pos_{axis}")), _f(r.get(f"vspeed_{axis}"))) for r in rows]
    pts = [p for p in pts if math.isfinite(p[0]) and math.isfinite(p[1])]
    pts.sort(key=lambda p: p[0])
    a = np.array(pts, dtype=float).reshape(-1, 3)
    return GantrySeries(a[:, 0], a[:, 1], a[:, 2])


def read_csv_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------------------------- epochs
def epoch_ids(enc: EncoderSeries, mm_per_px: float = NOMINAL_MM_PER_PX) -> np.ndarray:
    """An id per sample; it increments wherever the count jumps further than any motion could."""
    ids = np.zeros(len(enc), dtype=int)
    if len(enc) < 2:
        return ids
    dt = np.diff(enc.t)
    jump_mm = np.abs(np.diff(enc.x)) * abs(mm_per_px)
    reset = jump_mm > MAX_SPEED_MM_S * np.maximum(dt, 0.0) + RESET_MARGIN_MM
    ids[1:] = np.cumsum(reset)
    return ids


def encoder_at(enc: EncoderSeries, ids: np.ndarray, tq: np.ndarray
               ) -> tuple[np.ndarray, np.ndarray]:
    """The encoder position at query times, interpolated between the samples either side. NaN where
    the query is outside the recording, the gap is longer than ``MAX_GAP_S``, or the two samples sit
    in different epochs. Returns (x_px, epoch id; -1 where NaN)."""
    n = len(enc)
    x = np.full(tq.shape, np.nan)
    e = np.full(tq.shape, -1, dtype=int)
    if n < 2:
        return x, e
    j = np.searchsorted(enc.t, tq, side="right")  # enc.t[j-1] <= tq < enc.t[j]
    ok = (j > 0) & (j < n)
    lo = np.clip(j - 1, 0, n - 1)
    hi = np.clip(j, 0, n - 1)
    gap = enc.t[hi] - enc.t[lo]
    ok &= (gap <= MAX_GAP_S) & (ids[lo] == ids[hi])
    w = np.where(gap > 0, (tq - enc.t[lo]) / np.where(gap > 0, gap, 1.0), 0.0)
    x = np.where(ok, enc.x[lo] + w * (enc.x[hi] - enc.x[lo]), np.nan)
    e = np.where(ok, ids[lo], -1)
    return x, e


# ---------------------------------------------------------------------------------- alignment
def change_points(enc: EncoderSeries) -> np.ndarray:
    """A mask of the samples worth interpolating between: where the count changed, plus both ends
    of every hold longer than three refreshes (a real stop). Meteor may serve a cached count that
    refreshes slower than VPI polls it; the repeats between refreshes are stale, and interpolating
    through them would draw a staircase. The first read of each new value is the freshest view."""
    n = len(enc)
    if n < 3:
        return np.ones(n, dtype=bool)
    new = np.r_[True, np.diff(enc.x) != 0]
    first = np.flatnonzero(new)
    upd = update_interval(enc) or 0.0
    keep = new.copy()
    keep[-1] = True
    last = np.r_[first[1:] - 1, n - 1]
    held = (enc.t[last] - enc.t[first]) > max(3 * upd, 0.06)
    keep[last[held]] = True
    # through a stop, keep a read every HOLD_STEP_S so long stops never look like a gap
    run = np.cumsum(new) - 1
    in_hold = held[run]
    bucket = np.floor((enc.t - enc.t[first][run]) / HOLD_STEP_S).astype(int)
    step = np.r_[True, (np.diff(bucket) != 0) | (np.diff(run) != 0)]
    keep |= in_hold & step
    return np.asarray(keep, dtype=bool)


def _subset(enc: EncoderSeries, m: np.ndarray) -> EncoderSeries:
    return EncoderSeries(enc.t[m], enc.x[m], enc.freq[m], enc.pd[m])


def travel_direction(gan: GantrySeries) -> np.ndarray:
    """+1/-1: the direction of the most recent motion at each gantry sample (held through stops),
    0 before the first move. From the reported speed, else from the position change."""
    v = np.nan_to_num(gan.speed, nan=0.0)
    if not np.any(np.abs(v) >= MOVING_MM_S) and len(gan) > 1:
        v = np.r_[0.0, np.diff(gan.pos)] * 1e3  # no speed reported: use the position change
    s = np.where(np.abs(v) >= MOVING_MM_S, np.sign(v), 0.0)
    idx = np.where(s != 0, np.arange(s.size), 0)
    idx = np.maximum.accumulate(idx)
    return np.where(np.maximum.accumulate(s != 0), s[idx], 0.0)


@dataclass
class Alignment:
    mm_per_px: float  # signed: negative when the count falls as the gantry position rises
    offsets_mm: dict[int, float]
    lag_s: float
    backlash_mm: float  # gantry reads this much further along after moving + than after moving -
    scale_fitted: bool
    lag_fitted: bool
    backlash_fitted: bool
    n: int
    n_trimmed: int
    span_mm: float
    rms_mm: float
    p95_mm: float
    max_mm: float
    t: np.ndarray = field(repr=False)  # gantry sample times used
    pos: np.ndarray = field(repr=False)  # gantry positions used
    resid: np.ndarray = field(repr=False)  # gantry - fitted encoder, mm
    speed: np.ndarray = field(repr=False)  # gantry reported speed at those samples
    direction: np.ndarray = field(repr=False)
    scale_se_ppm: float | None = None  # one standard error, widened for correlated residuals
    backlash_se_mm: float | None = None

    @property
    def scale_ppm(self) -> float:
        return (abs(self.mm_per_px) / NOMINAL_MM_PER_PX - 1.0) * 1e6


def _design(x: np.ndarray, e: np.ndarray, d: np.ndarray | None, with_x: bool
            ) -> tuple[np.ndarray, list[int]]:
    """Columns: [x if fitted], one offset per epoch, [d/2 if backlash is fitted]."""
    eps = sorted({int(v) for v in e})
    cols = [(e == k).astype(float) for k in eps]
    if d is not None:
        cols.append(d / 2.0)
    if with_x:
        cols.insert(0, x)
    return np.stack(cols, axis=1), eps


def _solve(x: np.ndarray, e: np.ndarray, y: np.ndarray, scale: float | None,
           d: np.ndarray | None) -> tuple[float, dict[int, float], float, np.ndarray]:
    """Least squares y = a*x + b[e] + (h/2)*d. ``scale`` fixes a; ``d`` None leaves h out."""
    design, eps = _design(x, e, d, scale is None)
    rhs = y if scale is None else y - scale * x
    coef, *_ = np.linalg.lstsq(design, rhs, rcond=None)
    i = 0
    if scale is None:
        a, i = float(coef[0]), 1
    else:
        a = float(scale)
    offsets = {k: float(coef[i + j]) for j, k in enumerate(eps)}
    h = float(coef[-1]) if d is not None else 0.0
    fit = a * x + np.array([offsets[int(k)] for k in e]) + (h / 2.0 * d if d is not None else 0.0)
    return a, offsets, h, y - fit


def align(enc: EncoderSeries, gan: GantrySeries, *, lags: np.ndarray = LAGS_S,
          scale: float | None = None) -> Alignment | None:
    """Fit gantry = a*encoder + b[epoch] + backlash/2*direction at the best host-time lag.

    ``scale`` fixes ``a`` (a stored calibration); otherwise ``a`` is fitted when there is at least
    ``MIN_SPAN_MM`` of travel, and nominal (sign from the data) when there is not. The backlash term
    is fitted only when the gantry was seen *stopped* after moving each way: at constant speed a
    direction offset and a time lag look identical, and only the stops tell them apart. None when
    fewer than ``MIN_PAIRS`` samples overlap."""
    if len(enc) < 2 or len(gan) < MIN_PAIRS:
        return None
    keep = change_points(enc)
    ids = epoch_ids(enc)[keep]  # re-zeros are judged on the raw samples (fine time steps)
    cp = _subset(enc, keep)
    spd = np.abs(np.nan_to_num(gan.speed, nan=0.0))
    moving = spd >= MOVING_MM_S
    dirn = travel_direction(gan)
    x0, _e0 = encoder_at(cp, ids, gan.t)
    ok0 = np.isfinite(x0)
    if ok0.sum() < MIN_PAIRS:
        return None
    span_mm = float(np.ptp(gan.pos[ok0]))
    fit_scale = scale is None and span_mm >= MIN_SPAN_MM
    fixed: float | None = scale
    if scale is None and not fit_scale:
        # too little travel to fit a scale: nominal magnitude, sign from the data if it moved
        sign = 1.0
        if np.ptp(x0[ok0]) > 0 and np.ptp(gan.pos[ok0]) > 0:
            c = np.corrcoef(x0[ok0], gan.pos[ok0])[0, 1]
            sign = -1.0 if math.isfinite(c) and c < 0 else 1.0
        fixed = sign * NOMINAL_MM_PER_PX
    lag_fitted = int((moving & ok0).sum()) >= MIN_MOVING_PAIRS
    if not lag_fitted:
        lags = np.array([0.0])
    stopped = ~moving & ok0
    backlash_fitted = (int((stopped & (dirn > 0)).sum()) >= 3
                       and int((stopped & (dirn < 0)).sum()) >= 3)
    d_all = dirn if backlash_fitted else None
    a_fix = None if fit_scale else fixed

    def solve_at(lag: float, keep: np.ndarray | None = None
                 ) -> tuple[np.ndarray, float, dict[int, float], float, np.ndarray]:
        x, e = encoder_at(cp, ids, gan.t - lag)
        ok = np.isfinite(x) if keep is None else (np.isfinite(x) & keep)
        if ok.sum() < MIN_PAIRS:
            return ok, math.nan, {}, 0.0, np.array([])
        a, off, h, r = _solve(x[ok], e[ok], gan.pos[ok], a_fix,
                              d_all[ok] if d_all is not None else None)
        return ok, a, off, h, r

    costs = []
    for lag in lags:
        ok, _a, _o, _h, r = solve_at(float(lag))
        costs.append(float(np.sqrt(np.mean(r ** 2))) if r.size else math.inf)
    c = np.array(costs)
    if not np.isfinite(c).any():
        return None
    i = int(np.argmin(np.where(np.isfinite(c), c, np.inf)))
    best = float(lags[i])
    if 0 < i < len(lags) - 1 and np.isfinite(c[i - 1:i + 2]).all():
        den = c[i - 1] - 2 * c[i] + c[i + 1]
        if den > 0:
            frac = float(np.clip(0.5 * (c[i - 1] - c[i + 1]) / den, -1, 1))
            best += frac * float(lags[1] - lags[0])

    ok, a, offsets, h, r = solve_at(best)
    # one robust pass: drop gross outliers (a dropped poll, a stale read), then refit
    mad = float(np.median(np.abs(r - np.median(r)))) * 1.4826
    good = np.abs(r - np.median(r)) <= max(5 * mad, 0.05)
    n_trim = int((~good).sum())
    if n_trim and good.sum() >= MIN_PAIRS:
        keep = np.zeros(ok.shape, dtype=bool)
        keep[np.flatnonzero(ok)[good]] = True
        ok, a, offsets, h, r = solve_at(best, keep)
    absr = np.abs(r)
    se_a, se_h = _standard_errors(cp, ids, gan, best, ok, r, d_all, fit_scale)
    return Alignment(
        mm_per_px=float(a), offsets_mm=offsets, lag_s=best, backlash_mm=h,
        scale_fitted=fit_scale, lag_fitted=lag_fitted, backlash_fitted=backlash_fitted,
        n=int(ok.sum()), n_trimmed=n_trim, span_mm=span_mm,
        rms_mm=float(np.sqrt(np.mean(r ** 2))), p95_mm=float(np.percentile(absr, 95)),
        max_mm=float(absr.max()), t=gan.t[ok], pos=gan.pos[ok], resid=r, speed=gan.speed[ok],
        direction=dirn[ok],
        scale_se_ppm=None if se_a is None else se_a / NOMINAL_MM_PER_PX * 1e6,
        backlash_se_mm=se_h,
    )


def _standard_errors(cp: EncoderSeries, ids: np.ndarray, gan: GantrySeries, lag: float,
                     ok: np.ndarray, r: np.ndarray, d_all: np.ndarray | None, fit_scale: bool
                     ) -> tuple[float | None, float | None]:
    """Standard errors of the fitted scale (mm/px) and backlash (mm) from the least-squares
    covariance, widened by sqrt((1+rho)/(1-rho)) for the lag-1 correlation rho of the residuals:
    neighbouring samples aren't independent, and ignoring that would overstate the certainty."""
    x, e = encoder_at(cp, ids, gan.t - lag)
    x, e = x[ok], e[ok]
    d = d_all[ok] if d_all is not None else None
    design, _ = _design(x, e, d, fit_scale)
    n, k = design.shape
    if n <= k + 2:
        return None, None
    sigma2 = float(np.sum(r ** 2)) / (n - k)
    rho = float(np.corrcoef(r[:-1], r[1:])[0, 1]) if r.size > 3 and np.std(r) > 0 else 0.0
    rho = min(max(rho if math.isfinite(rho) else 0.0, 0.0), 0.95)
    infl = math.sqrt((1 + rho) / (1 - rho))
    cov = sigma2 * np.linalg.pinv(design.T @ design)
    se_a = math.sqrt(max(float(cov[0, 0]), 0.0)) * infl if fit_scale else None
    se_h = math.sqrt(max(float(cov[-1, -1]), 0.0)) * infl if d is not None else None
    return se_a, se_h


# ---------------------------------------------------------------------------------- kinematics
@dataclass(frozen=True)
class Kinematics:
    t: np.ndarray  # uniform grid, s
    pos_px: np.ndarray
    speed_px_s: np.ndarray
    accel_px_s2: np.ndarray
    epoch: np.ndarray
    update_dt_s: float | None  # how often the encoder value actually changed while moving
    window_s: float


def _smooth(v: np.ndarray, n: int) -> np.ndarray:
    if n <= 1 or v.size < n:
        return v
    k = np.ones(n) / n
    pad = n // 2
    vp = np.pad(v, (pad, n - 1 - pad), mode="edge")
    return np.convolve(vp, k, mode="valid")


def update_interval(enc: EncoderSeries) -> float | None:
    """Median time between changes of the encoder value while it was changing: how fresh Meteor's
    count really is (it may be served from a cache that updates slower than VPI samples it)."""
    if len(enc) < 3:
        return None
    ch = np.flatnonzero(np.diff(enc.x) != 0) + 1
    if ch.size < 3:
        return None
    d = np.diff(enc.t[ch])
    d = d[d <= MAX_GAP_S]
    return float(np.median(d)) if d.size else None


def kinematics(enc: EncoderSeries) -> Kinematics | None:
    """Position, speed and acceleration on a uniform grid, per epoch, never across a gap. Smoothed
    over at least three encoder updates so a slowly refreshed count doesn't read as jerky motion."""
    if len(enc) < 3:
        return None
    upd = update_interval(enc)
    keep = change_points(enc)
    ids = epoch_ids(enc)[keep]
    enc = _subset(enc, keep)
    window = max(0.1, 3 * (upd or 0.0))
    n = max(1, int(round(window / GRID_DT_S)))
    ts, xs, vs, accs, es = [], [], [], [], []
    for k in np.unique(ids):
        m = ids == k
        t, x = enc.t[m], enc.x[m]
        if t.size < 2:
            continue
        # split the epoch at gaps
        cut = np.flatnonzero(np.diff(t) > MAX_GAP_S) + 1
        for tt, xx in zip(np.split(t, cut), np.split(x, cut), strict=True):
            if tt.size < 2 or tt[-1] - tt[0] < 2 * GRID_DT_S:
                continue
            g = np.arange(tt[0], tt[-1], GRID_DT_S)
            p = np.interp(g, tt, xx)
            ps = _smooth(p, n)
            v = _smooth(np.gradient(ps, GRID_DT_S), n)
            a = _smooth(np.gradient(v, GRID_DT_S), n)
            ts.append(g)
            xs.append(p)
            vs.append(v)
            accs.append(a)
            es.append(np.full(g.shape, int(k)))
    if not ts:
        return None
    return Kinematics(np.concatenate(ts), np.concatenate(xs), np.concatenate(vs),
                      np.concatenate(accs), np.concatenate(es), upd, window)


# ---------------------------------------------------------------------------------- passes
@dataclass(frozen=True)
class Pass:
    t0: float
    t1: float
    direction: int  # +1 / -1 in gantry mm
    start_mm: float
    end_mm: float
    cruise_enc_mm_s: float
    cruise_gantry_mm_s: float | None
    speed_error_pct: float | None
    peak_accel_mm_s2: float
    peak_decel_mm_s2: float
    resid_rms_mm: float | None


def passes(kin: Kinematics, al: Alignment, gan: GantrySeries,
           *, min_travel_mm: float = 5.0, min_s: float = 0.3) -> list[Pass]:
    """Each continuous stretch of encoder motion: where it went, its cruise speed by the encoder and
    by the gantry, its peak acceleration and deceleration, and how well the two agreed in it."""
    a = al.mm_per_px
    v = kin.speed_px_s * a
    acc = kin.accel_px_s2 * a
    moving = np.abs(v) >= MOVING_MM_S
    # break runs at grid discontinuities too
    brk = np.flatnonzero((np.diff(kin.t) > 1.5 * GRID_DT_S) | (np.diff(kin.epoch) != 0)) + 1
    edges = np.flatnonzero(np.diff(np.r_[0, moving.astype(int), 0]))
    out: list[Pass] = []
    for s, e in zip(edges[::2], edges[1::2], strict=True):
        cuts = [c for c in brk if s < c < e]
        for s2, e2 in zip([s, *cuts], [*cuts, e], strict=True):
            if e2 - s2 < 2:
                continue
            t0, t1 = float(kin.t[s2]), float(kin.t[e2 - 1])
            ep = int(kin.epoch[s2])
            off = al.offsets_mm.get(ep)
            if off is None:
                continue
            p0, p1 = a * kin.pos_px[s2] + off, a * kin.pos_px[e2 - 1] + off
            if t1 - t0 < min_s or abs(p1 - p0) < min_travel_mm:
                continue
            seg_v = np.abs(v[s2:e2])
            cruise = seg_v >= 0.9 * seg_v.max()
            cruise_enc = float(np.median(seg_v[cruise]))
            gm = (gan.t - al.lag_s >= t0) & (gan.t - al.lag_s <= t1)
            gs = np.abs(gan.speed[gm])
            gs = gs[np.isfinite(gs)]
            cruise_g = float(np.median(gs[gs >= 0.9 * gs.max()])) if gs.size else None
            err = ((cruise_g / cruise_enc - 1) * 100) if cruise_g and cruise_enc > 0 else None
            sign = 1 if p1 >= p0 else -1
            seg_a = acc[s2:e2] * sign  # + speeds up along the direction of travel
            rm = (al.t - al.lag_s >= t0) & (al.t - al.lag_s <= t1)
            rr = al.resid[rm]
            out.append(Pass(t0, t1, sign, float(p0), float(p1), cruise_enc, cruise_g, err,
                            float(seg_a.max()), float(-seg_a.min()),
                            float(np.sqrt(np.mean(rr ** 2))) if rr.size else None))
    return out


# ---------------------------------------------------------------------------------- backlash
PAIR_BIN_MM = 1.0


def paired_backlash(al: Alignment) -> dict[str, Any] | None:
    """Backlash measured where it can't be confused with anything else: at positions where the
    gantry *stopped* after moving each way (the sweep's stepped passes). At a stop the time lag
    doesn't matter, and comparing the two directions at the same place cancels any error along the
    axis. Each such position gives one estimate (after-+ minus after-−, of gantry minus encoder);
    the median of them is the backlash, their spread its standard error. None with fewer than two
    paired positions (the fitted term is all there is then)."""
    if al.n == 0:
        return None
    stopped = np.abs(np.nan_to_num(al.speed, nan=0.0)) < MOVING_MM_S
    raw = al.resid + al.backlash_mm / 2.0 * al.direction  # disagreement with the h term put back
    b = np.round(al.pos / PAIR_BIN_MM).astype(int)
    diffs: list[float] = []
    for k in np.unique(b[stopped]):
        m = stopped & (b == k)
        fwd, back = m & (al.direction > 0), m & (al.direction < 0)
        if fwd.sum() >= 2 and back.sum() >= 2:
            diffs.append(float(np.median(raw[fwd]) - np.median(raw[back])))
    if len(diffs) < 2:
        return None
    d = np.array(diffs)
    se = 1.2533 * float(np.std(d, ddof=1)) / math.sqrt(d.size)  # SE of a median
    return {"backlash_mm": float(np.median(d)), "se_mm": se, "positions": int(d.size)}


# ---------------------------------------------------------------------------------- product detect
def pd_events(enc: EncoderSeries, al: Alignment) -> list[dict[str, float]]:
    """Each product detect Meteor counted, as the stretch of travel it happened in. Meteor reports
    the count with the encoder position, so a new detect lies between the position of the last
    read before it and the first read after: ``lo_mm``..``hi_mm`` in gantry millimetres (``pos_mm``
    is the middle). The stretch is short when moving slowly or when Meteor refreshes often."""
    if len(enc) < 2 or not np.isfinite(enc.pd).any():
        return []
    ids = epoch_ids(enc)
    out: list[dict[str, float]] = []
    pd = enc.pd
    for k in range(1, len(enc)):
        if not (math.isfinite(pd[k]) and math.isfinite(pd[k - 1]) and pd[k] > pd[k - 1]):
            continue  # no new detect here (a drop is a new job's count starting over)
        if ids[k] != ids[k - 1]:
            continue
        off = al.offsets_mm.get(int(ids[k]))
        dt = float(enc.t[k] - enc.t[k - 1])
        if off is None or dt <= 0 or dt > MAX_GAP_S:
            continue
        p0 = float(al.mm_per_px * enc.x[k - 1] + off)
        p1 = float(al.mm_per_px * enc.x[k] + off)
        out.append({"t": float(enc.t[k]), "lo_mm": min(p0, p1), "hi_mm": max(p0, p1),
                    "pos_mm": 0.5 * (p0 + p1), "uncertainty_mm": abs(p1 - p0) / 2.0,
                    "direction": float(np.sign(p1 - p0)), "count": float(pd[k])})
    return out


def pd_summary(events: list[dict[str, float]]) -> dict[str, Any] | None:
    """Where the PD sensor fires, per direction of travel. Every detect bounds the trigger point
    to a stretch of travel; where all the stretches overlap is where it must be, and that overlap
    narrows with every pass (each falls at a different phase of Meteor's refresh). If they don't
    all overlap — the sensor isn't repeatable to within a read, or it moved — the estimate falls
    back to the average of the middles and says so."""
    if not events:
        return None
    out: dict[str, Any] = {"n": len(events)}
    for name, sign in (("forward", 1.0), ("backward", -1.0)):
        sel = [e for e in events if e["direction"] == sign]
        if not sel:
            continue
        lo = max(e["lo_mm"] for e in sel)
        hi = min(e["hi_mm"] for e in sel)
        mids = np.array([e["pos_mm"] for e in sel])
        g: dict[str, Any] = {"n": len(sel), "mid_spread_mm": float(np.ptp(mids))}
        if lo <= hi:
            g.update(method="overlap", position_mm=0.5 * (lo + hi), uncertainty_mm=0.5 * (hi - lo),
                     lo_mm=lo, hi_mm=hi)
        else:
            se = float(mids.std(ddof=1) / math.sqrt(mids.size)) if mids.size > 1 else None
            g.update(method="average (the detects don't all overlap)",
                     position_mm=float(mids.mean()), uncertainty_mm=se,
                     inconsistent_by_mm=float(lo - hi))
        out[name] = g
    return out


# ---------------------------------------------------------------------------------- report
def error_by_position(al: Alignment, bin_mm: float = POSITION_BIN_MM) -> list[dict[str, Any]]:
    """Median residual per position bin, per direction of the last move: the shape of any belt or
    rack error along the axis that the straight-line fit (and the backlash term) leave behind."""
    if al.n == 0:
        return []
    d = al.direction
    b = np.floor(al.pos / bin_mm).astype(int)
    rows: list[dict[str, Any]] = []
    for k in np.unique(b):
        m = b == k
        row: dict[str, Any] = {"pos_mm": float((k + 0.5) * bin_mm), "n": int(m.sum()),
                               "median_mm": float(np.median(al.resid[m]))}
        for name, sel in (("fwd", d > 0), ("back", d < 0)):
            mm = m & sel
            row[f"{name}_mm"] = float(np.median(al.resid[mm])) if mm.any() else None
            row[f"{name}_n"] = int(mm.sum())
        rows.append(row)
    return rows


def fire_frequency_check(enc: EncoderSeries, kin: Kinematics) -> dict[str, Any] | None:
    """Meteor's fire frequency is the pixel clock it derives from the encoder, averaged over 1 s. In
    steady motion it should equal the encoder's own speed in px/s; a mismatch means the clock and
    the count disagree (a cfg or wiring issue), not a gantry problem."""
    if not np.isfinite(enc.freq).any():
        return None
    # steady: speed varied < 2 % over the preceding second
    v = np.abs(kin.speed_px_s)
    ratios: list[float] = []
    n1 = int(round(1.0 / GRID_DT_S))
    for t, f in zip(enc.t, enc.freq, strict=True):
        if not math.isfinite(f) or f <= 0:
            continue
        j = int(np.searchsorted(kin.t, t))
        if j < n1 or j >= kin.t.size or kin.t[j] - t > 2 * GRID_DT_S:
            continue
        w = v[j - n1:j]
        if w.min() <= 0 or (w.max() - w.min()) / w.mean() > 0.02:
            continue
        ratios.append(f / float(w.mean()))
    if len(ratios) < 3:
        return None
    r = np.array(ratios)
    return {"ratio_median": float(np.median(r)), "n": int(r.size),
            "spread_pct": float((np.percentile(r, 95) - np.percentile(r, 5)) * 100)}


def meteor_ratio_suggestion(mm_per_px: float, multiplier: int, divider: int,
                            max_den: int = 4095) -> dict[str, Any]:
    """If the gantry is the reference: the cfg ``Multiplier/Divider`` that would make one pixel
    exactly 25.4/720 mm of measured travel. Pixels per count scale with the measured mm per pixel:
    a pixel that covers too much travel needs more pixels per count."""
    ratio = Fraction(abs(mm_per_px) / NOMINAL_MM_PER_PX).limit_denominator(10**9)
    want = Fraction(multiplier, divider) * ratio
    best = want.limit_denominator(max_den)
    return {"current": {"multiplier": multiplier, "divider": divider},
            "suggested": {"multiplier": best.numerator, "divider": best.denominator},
            "residual_ppm": float((best / want - 1) * 1e6)}


def _decimate(n: int) -> np.ndarray:
    return np.unique(np.linspace(0, n - 1, min(n, MAX_POINTS)).round().astype(int)) if n else \
        np.array([], dtype=int)


def compare(enc: EncoderSeries, gan: GantrySeries, *, scale: float | None = None,
            encoder_cfg: tuple[int, int] | None = None) -> dict[str, Any]:
    """The full encoder-vs-gantry report, JSON-ready. ``status``: ``no_encoder`` (nothing recorded),
    ``no_gantry``, ``no_overlap`` (the two never overlap in time), ``no_motion`` (the encoder never
    moved), ``ok``."""
    base: dict[str, Any] = {"encoder_samples": len(enc), "gantry_samples": len(gan),
                            "nominal_mm_per_px": NOMINAL_MM_PER_PX}
    if len(enc) < 2:
        return {**base, "status": "no_encoder"}
    if len(gan) < MIN_PAIRS:
        return {**base, "status": "no_gantry"}
    ids = epoch_ids(enc)
    base["epochs"] = int(ids.max()) + 1 if ids.size else 0
    base["update_dt_s"] = update_interval(enc)
    if np.ptp(enc.x) == 0:
        return {**base, "status": "no_motion"}
    al = align(enc, gan, scale=scale)
    if al is None:
        return {**base, "status": "no_overlap"}
    kin = kinematics(enc)
    ps = passes(kin, al, gan) if kin is not None else []
    summary: dict[str, Any] = {
        "mm_per_px": al.mm_per_px, "scale_ppm": al.scale_ppm, "scale_fitted": al.scale_fitted,
        "direction": "same" if al.mm_per_px > 0 else "inverted",
        "offsets_mm": {str(k): v for k, v in al.offsets_mm.items()},
        "lag_ms": al.lag_s * 1000, "lag_fitted": al.lag_fitted,
        "backlash_fitted": al.backlash_fitted,
        "rms_mm": al.rms_mm, "p95_mm": al.p95_mm, "max_mm": al.max_mm,
        "pairs": al.n, "trimmed": al.n_trimmed, "span_mm": al.span_mm,
        "error_over_span_mm": al.scale_ppm * 1e-6 * al.span_mm,
    }
    if kin is not None:
        a = al.mm_per_px
        speed_enc = np.interp(al.t - al.lag_s, kin.t, kin.speed_px_s * a, left=np.nan, right=np.nan)
        mv = np.isfinite(speed_enc) & np.isfinite(al.speed) & (np.abs(al.speed) >= MOVING_MM_S)
        if mv.any():
            d = al.speed[mv] - speed_enc[mv]
            summary["speed_rms_mm_s"] = float(np.sqrt(np.mean(d ** 2)))
            summary["speed_bias_mm_s"] = float(np.mean(d))
        summary["peak_speed_mm_s"] = float(np.max(np.abs(kin.speed_px_s * a)))
        summary["peak_accel_mm_s2"] = float(np.max(np.abs(kin.accel_px_s2 * a)))
        summary["smoothing_s"] = kin.window_s
    pb = paired_backlash(al)
    if pb is not None:
        summary["backlash_mm"], summary["backlash_se_mm"] = pb["backlash_mm"], pb["se_mm"]
        summary["backlash_method"] = f"paired stops at {pb['positions']} positions"
    else:
        summary["backlash_mm"] = al.backlash_mm if al.backlash_fitted else None
        summary["backlash_se_mm"] = None  # a fitted term's statistical error would overstate it
        summary["backlash_method"] = ("fitted from end stops only (confounded with error along "
                                      "the axis)" if al.backlash_fitted else None)
    # distinguishable from none: beyond two standard errors AND the gantry's 0.1 mm readout
    bl, bse = summary["backlash_mm"], summary["backlash_se_mm"]
    summary["backlash_significant"] = (
        bl is not None and bse is not None and abs(bl) > max(2 * bse, 0.1))
    summary["scale_se_ppm"] = al.scale_se_ppm
    ff = fire_frequency_check(enc, kin) if kin is not None else None
    out: dict[str, Any] = {**base, "status": "ok", "summary": summary,
                           "error_by_position": error_by_position(al), "fire_frequency": ff}
    if encoder_cfg and al.scale_fitted:
        out["meteor_ratio"] = meteor_ratio_suggestion(al.mm_per_px, *encoder_cfg)
    out["passes"] = [p.__dict__ for p in ps[:500]]
    ev = pd_events(enc, al)
    out["pd"] = pd_summary(ev)
    out["pd_events"] = ev[:500]
    t0 = float(min(enc.t[0], gan.t[0]))
    i = _decimate(al.n)
    out["residual_series"] = [{"t": float(al.t[k] - t0), "pos_mm": float(al.pos[k]),
                               "resid_mm": float(al.resid[k])} for k in i]
    if kin is not None:
        a = al.mm_per_px
        gi = _decimate(len(gan))
        out["gantry_speed_series"] = [{"t": float(gan.t[k] - al.lag_s - t0),
                                       "v": float(gan.speed[k])} for k in gi
                                      if math.isfinite(float(gan.speed[k]))]
        ki = _decimate(int(kin.t.size))
        out["encoder_series"] = [{"t": float(kin.t[k] - t0), "v": float(kin.speed_px_s[k] * a),
                                  "a": float(kin.accel_px_s2[k] * a)} for k in ki]
    return out

