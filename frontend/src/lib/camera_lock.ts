// Locks the science camera for a print. Each still reopens the camera, and on auto it kept adjusting a
// little per photo: one real print turned pink, orange and purple across 34 layers. So before every
// still, white balance, exposure and focus go to manual at the SAME values, and what the camera reads
// back is sent with the photo. The operator turns that report into warnings (vision/still_check.py).

import type { OverviewSettings } from "./overview_settings.ts";

export interface LockTrack {
  label?: string;
  getCapabilities?: () => unknown;
  getSettings: () => unknown;
  applyConstraints: (c: MediaTrackConstraints) => Promise<void>;
}
export interface LockValues { exposureTime: number | null; colorTemperature: number | null }
export type LockStatus = "locked" | "refused" | "unknown" | "unsupported";
export interface LockItem { target: number | null; actual: number | null; status: LockStatus; note?: string }
export interface CameraReport {
  label?: string;
  device_id?: string;
  requested?: { width: number; height: number };
  settings: Record<string, unknown>;
  lock: { exposure: LockItem; white_balance: LockItem; focus: LockItem };
}
export interface LockDeps {
  /** Mean gray of the current frame, or null when it can't be read. */
  brightness: () => number | null;
  sleep: (ms: number) => Promise<void>;
  now: () => number;
}
export interface StillWarning { code: string; text: string }

/** The ELP's factory white balance (GET_DEF, tests/fixtures/uvc). A fixed value, not the current auto
 *  one: auto white balance is what went pink over plain powder. */
const DEFAULT_WB_K = 4650;
const SETTLE_MS = 700; // ~5 frames at the still mode's 7.5 fps: the new values must reach the frame
const POLL_MS = 300;
const STEADY = 0.015; // auto exposure has settled when brightness moves less than this per poll
const MATCH = 0.1; // the locked frame must be this close to the settled auto frame
/** Real prints: a photo takes 3.5-5.4 s of the 10 s the print waits (capture_gate.py). */
const BUDGET_MS = 4000;

type Bag = Record<string, unknown>;
const bag = (v: unknown): Bag => (v && typeof v === "object" ? v as Bag : {});
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const why = (e: unknown) => (e instanceof Error ? e.message || e.name : String(e));
const canManual = (caps: Bag, mode: string) => Array.isArray(caps[mode]) && (caps[mode] as unknown[]).includes("manual");
const rangeOf = (v: unknown) => {
  const r = bag(v);
  const min = num(r.min), max = num(r.max);
  return min !== null && max !== null && max > min ? { min, max, step: num(r.step) ?? 0 } : null;
};
const apply = async (t: LockTrack, c: Bag): Promise<string | null> => {
  try { await t.applyConstraints({ advanced: [c] } as MediaTrackConstraints); return null; } catch (e) { return why(e); }
};

/** Wait until auto exposure stops moving. Returns the settled brightness, or null if it never settled. */
async function settleAuto(d: LockDeps, until: number): Promise<number | null> {
  let last = d.brightness();
  let steady = 0;
  while (steady < 2 && d.now() + POLL_MS <= until) {
    await d.sleep(POLL_MS);
    const b = d.brightness();
    steady = b !== null && last !== null && Math.abs(b - last) <= STEADY * Math.max(last, 1) ? steady + 1 : 0;
    last = b;
  }
  return steady >= 2 ? last : null;
}

/** Lock white balance, exposure and focus. Values come from `run` (this print's earlier stills), else
 *  the ones saved in Camera settings, else a fixed white balance and the exposure auto settles on.
 *  Never throws: every problem ends up in the report. `values` holds only what really locked. */
export async function lockCamera(
  track: LockTrack, saved: OverviewSettings["manual"], run: LockValues | null, d: LockDeps,
): Promise<{ report: CameraReport; values: LockValues }> {
  const deadline = d.now() + BUDGET_MS;
  let caps: Bag = {};
  try { caps = bag(track.getCapabilities?.()); } catch { /* no capabilities: everything is unsupported */ }
  const settings = (): Bag => { try { return bag(track.getSettings()); } catch { return {}; } };
  const wbRange = canManual(caps, "whiteBalanceMode") ? rangeOf(caps.colorTemperature) : null;
  const exRange = canManual(caps, "exposureMode") ? rangeOf(caps.exposureTime) : null;
  const errors: Record<string, string | null> = {};
  let exposureNote: string | null = null;

  let wb: number | null = null;
  if (wbRange) {
    const inRange = DEFAULT_WB_K >= wbRange.min && DEFAULT_WB_K <= wbRange.max;
    wb = run?.colorTemperature ?? num(saved.colorTemperature) ?? (inRange ? DEFAULT_WB_K : num(settings().colorTemperature));
    errors.wb = await apply(track, { whiteBalanceMode: "manual", ...(wb !== null ? { colorTemperature: wb } : {}) });
  }

  const focusSupported = canManual(caps, "focusMode");
  // Hold focus where it is. Never send a position: moving it would void the bed calibration.
  if (focusSupported && settings().focusMode !== "manual") errors.focus = await apply(track, { focusMode: "manual" });

  let ex: number | null = null;
  if (exRange) {
    const setExposure = (v: number) => apply(track, { exposureMode: "manual", exposureTime: v });
    ex = run?.exposureTime ?? num(saved.exposureTime);
    if (ex !== null) {
      errors.ex = await setExposure(ex);
      await d.sleep(SETTLE_MS);
    } else {
      if (settings().exposureMode === "manual" && Array.isArray(caps.exposureMode) && caps.exposureMode.includes("continuous")) {
        await apply(track, { exposureMode: "continuous" });
      }
      const goal = await settleAuto(d, deadline - 3 * SETTLE_MS);
      ex = num(settings().exposureTime);
      // The exposure a camera reports while on auto can be stale, so trust the picture: correct until
      // the locked frame is as bright as the settled auto one (pixels are ~gamma 2.2).
      while (ex !== null) {
        errors.ex = await setExposure(ex);
        await d.sleep(SETTLE_MS);
        if (!goal) exposureNote = "auto exposure had not settled; trying again on the next photo";
        const got = d.brightness();
        if (errors.ex || !goal || !got) break;
        const off = got / goal;
        exposureNote = Math.abs(off - 1) <= MATCH ? null : `brightness is ${Math.round(off * 100)}% of auto's`;
        if (!exposureNote || d.now() + SETTLE_MS > deadline) break;
        const next = Math.round(Math.min(exRange.max, Math.max(exRange.min, ex * off ** -2.2)));
        if (next === ex) break;
        ex = next;
      }
    }
  } else {
    await d.sleep(wbRange ? SETTLE_MS : 0);
  }

  const now = settings();
  const item = (range: ReturnType<typeof rangeOf>, target: number | null, key: string, mode: string, err: string | null | undefined, note: string | null = null): LockItem => {
    const actual = num(now[key]);
    if (!range) return { target: null, actual, status: "unsupported" };
    if (err || note) return { target, actual, status: "refused", note: (err || note) as string };
    if (typeof now[mode] === "string" && now[mode] !== "manual") return { target, actual, status: "refused", note: `still on ${String(now[mode])}` };
    if (actual === null || target === null || typeof now[mode] !== "string") return { target, actual, status: "unknown" };
    // Drivers round: accept a step or 2 %.
    const ok = Math.abs(actual - target) <= Math.max(range.step, 0.02 * Math.abs(target));
    return { target, actual, status: ok ? "locked" : "refused" };
  };
  const exposure = item(exRange, ex, "exposureTime", "exposureMode", errors.ex, exposureNote);
  const white_balance = item(wbRange, wb, "colorTemperature", "whiteBalanceMode", errors.wb);
  const focus: LockItem = {
    target: null, actual: num(now.focusDistance),
    status: !focusSupported ? "unsupported" : errors.focus ? "refused" : typeof now.focusMode !== "string" ? "unknown" : now.focusMode === "manual" ? "locked" : "refused",
    ...(errors.focus ? { note: errors.focus } : {}),
  };
  return {
    report: { label: track.label, settings: now, lock: { exposure, white_balance, focus } },
    values: {
      exposureTime: exposure.status === "locked" ? ex : run?.exposureTime ?? null,
      colorTemperature: white_balance.status === "locked" ? wb : run?.colorTemperature ?? null,
    },
  };
}

/** Before a calibration or validation still: undo a print's lock (the camera keeps it), except where a
 *  value is saved in Camera settings. Does nothing when the camera is already on auto. */
export async function unlockForSetup(track: LockTrack, saved: OverviewSettings["manual"], d: LockDeps): Promise<void> {
  try {
    const caps = bag(track.getCapabilities?.());
    const now = bag(track.getSettings());
    let changed = false;
    for (const [mode, key] of [["exposureMode", "exposureTime"], ["whiteBalanceMode", "colorTemperature"]]) {
      const auto = Array.isArray(caps[mode]) && (caps[mode] as unknown[]).includes("continuous");
      if (auto && now[mode] === "manual" && num(saved[key]) === null) changed = (await apply(track, { [mode]: "continuous" })) === null || changed;
    }
    if (changed) await settleAuto(d, d.now() + BUDGET_MS);
  } catch { /* the still is worth more than the reset */ }
}

const RUN_KEY = "vpi.scienceLock";

/** The values this print locked on its first still (kept across a page reload), or null. */
export function loadRunLock(storage: Storage | null, run: string | null): LockValues | null {
  try {
    const v = bag(JSON.parse(storage?.getItem(RUN_KEY) ?? "null"));
    return run && v.run === run ? { exposureTime: num(v.exposureTime), colorTemperature: num(v.colorTemperature) } : null;
  } catch { return null; }
}
export function saveRunLock(storage: Storage | null, run: string | null, v: LockValues): void {
  if (!run) return;
  try { storage?.setItem(RUN_KEY, JSON.stringify({ run, ...v })); } catch { /* storage blocked: held in memory only */ }
}

/** Warnings that weren't already active on the previous still. */
export function newWarnings(active: string[], now: StillWarning[]): StillWarning[] {
  return now.filter((w) => !active.includes(w.code));
}
