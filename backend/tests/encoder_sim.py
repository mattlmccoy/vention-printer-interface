"""A simulated printhead gantry seen by both MachineMotion and Meteor's encoder, with known faults,
for the encoder-vs-gantry tests."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from vention_printer_interface.analysis.encoder_compare import (
    NOMINAL_MM_PER_PX,
    EncoderSeries,
    GantrySeries,
)


@dataclass
class Sim:
    enc: EncoderSeries
    gan: GantrySeries
    true_mm_per_px: float
    offset_mm: float


def trapezoid_moves(points: list[float], v: float, acc: float, dwell: float, t0: float,
                    jitter: np.ndarray | None = None,
                    dt: float = 0.001) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """True time, position and speed for moves between ``points`` with a trapezoidal profile."""
    ts, ps, vs = [], [], []
    t = t0
    for a, b in zip(points, points[1:], strict=False):
        d = abs(b - a)
        s = 1 if b >= a else -1
        ta = v / acc
        if acc * ta * ta >= d:  # triangular
            ta = math.sqrt(d / acc)
            tc = 0.0
            vm = acc * ta
        else:
            vm = v
            tc = (d - acc * ta * ta) / v
        extra = float(jitter[len(ts)]) if jitter is not None else 0.0
        tt = np.arange(0, 2 * ta + tc + dwell + extra, dt)
        pos = np.where(tt < ta, 0.5 * acc * tt ** 2,
                       np.where(tt < ta + tc, 0.5 * acc * ta ** 2 + vm * (tt - ta),
                                np.where(tt < 2 * ta + tc,
                                         d - 0.5 * acc * np.maximum(2 * ta + tc - tt, 0) ** 2, d)))
        spd = np.where(tt < ta, acc * tt, np.where(tt < ta + tc, vm,
                                                   np.where(tt < 2 * ta + tc,
                                                            acc * np.maximum(2 * ta + tc - tt, 0),
                                                            0.0)))
        ts.append(t + tt)
        ps.append(a + s * pos)
        vs.append(s * spd)
        t += float(tt[-1]) + dt
    return np.concatenate(ts), np.concatenate(ps), np.concatenate(vs)


def simulate(*, scale_ppm: float = 0.0, lag_s: float = 0.0, offset_mm: float = 12.5,
             inverted: bool = True, enc_update_s: float = 0.02, enc_poll_s: float = 0.02,
             gantry_poll_s: float = 0.2, reset_at_pass: int | None = None, reset_px: float = 5000,
             belt_error_mm: float = 0.0, belt_period_mm: float = 200.0,
             backlash_mm: float = 0.0, passes: int = 8, span: tuple[float, float] = (50, 850),
             speed: float = 100.0, acc: float = 500.0, seed: int = 1, freq: bool = True,
             points: list[float] | None = None, pd_at_mm: float | None = None,
             phase_jitter: bool = False) -> Sim:
    rng = np.random.default_rng(seed)
    pts = points or [span[0]] + [span[1] if i % 2 == 0 else span[0] for i in range(passes)]
    # phase_jitter: each move starts at a random point of Meteor's refresh cycle, as on a real
    # machine (a uniform extra dwell of up to 0.25 s)
    jit = np.random.default_rng(seed + 99).uniform(0, 0.25, len(pts)) if phase_jitter else None
    t, pos, v = trapezoid_moves(pts, speed, acc, dwell=0.5, t0=1_790_000_000.0, jitter=jit)
    mm_per_px = NOMINAL_MM_PER_PX * (1 + scale_ppm * 1e-6) * (-1 if inverted else 1)
    # what MachineMotion reports: true position + periodic belt error + direction backlash, 0.1 mm
    sgn = np.sign(v)
    last = np.maximum.accumulate(np.where(sgn != 0, np.arange(sgn.size), 0))
    dirn = sgn[last]
    belt = belt_error_mm * np.sin(2 * np.pi * pos / belt_period_mm)
    reported = pos + belt + backlash_mm / 2 * dirn
    # the encoder: true position -> px, refreshed every enc_update_s (Meteor's cache)
    x_true = (pos - offset_mm) / mm_per_px
    upd_t = np.arange(t[0], t[-1], enc_update_s)
    x_upd = np.round(np.interp(upd_t, t, x_true))
    if reset_at_pass is not None:
        # the count is re-zeroed while stopped at the end of pass `reset_at_pass`
        stops = np.flatnonzero(np.diff((np.abs(v) < 1e-9).astype(int)) == 1)
        t_reset = t[stops[reset_at_pass]] + 0.2
        x_upd = np.where(upd_t >= t_reset, x_upd - reset_px, x_upd)
    poll = np.arange(t[0], t[-1], enc_poll_s)
    poll = poll + rng.uniform(0, 0.002, poll.size)
    j = np.clip(np.searchsorted(upd_t, poll, side="right") - 1, 0, upd_t.size - 1)
    ex = x_upd[j]
    # fire frequency: |px/s| averaged over the last 1 s
    vpx = np.abs(np.interp(poll, t, v)) / abs(mm_per_px)
    if freq:
        k = int(round(1.0 / enc_poll_s))
        f = np.convolve(vpx, np.ones(k) / k, mode="full")[: vpx.size]
    else:
        f = np.full(vpx.shape, np.nan)
    # product detect: a sensor at pd_at_mm counts each forward crossing; Meteor reports the count
    # from the same status snapshot as the position, so it is cached the same way
    pdc = np.zeros_like(poll)
    if pd_at_mm is not None:
        cross = t[1:][(pos[:-1] < pd_at_mm) & (pos[1:] >= pd_at_mm)]
        pdc = np.searchsorted(cross, upd_t, side="right").astype(float)[j]
    enc = EncoderSeries(poll, ex.astype(float), f, pdc)
    # the gantry poll: sampled at its true time, stamped lag_s later, quantised to 0.1 mm
    gt = np.arange(t[0], t[-1], gantry_poll_s)
    gt = gt + rng.uniform(0, 0.03, gt.size)
    gp = np.round(np.interp(gt, t, reported), 1)
    gv = np.round(np.interp(gt, t, v), 3)
    gan = GantrySeries(gt + lag_s, gp, gv)
    return Sim(enc, gan, mm_per_px, offset_mm)
