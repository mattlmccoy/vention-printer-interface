/** Quick actions (2026-12-10): one strip of Spit / Clean / Park at spittoon / Home printhead on
 *  Print, Priming, Control and Meteor. The spit count and clean time/frequency are the values the
 *  Meteor › Nozzles spit & clean card last used (remembered in this browser). */

export interface QuickDefaults { spitCount: number; cleanS: number; cleanHz: number }
export const DEFAULT_QUICK: QuickDefaults = { spitCount: 200, cleanS: 5, cleanHz: 10000 };

type Store = Pick<Storage, "getItem" | "setItem"> | null;
const KEY = "vpi.quickActions.v1";

const clamp = (v: unknown, lo: number, hi: number, dflt: number): number => {
  const n = typeof v === "number" && Number.isFinite(v) ? v : dflt;
  return Math.min(hi, Math.max(lo, n));
};

function normalize(x: Partial<QuickDefaults>): QuickDefaults {
  return {
    spitCount: Math.round(clamp(x.spitCount, 1, 65535, DEFAULT_QUICK.spitCount)),
    cleanS: clamp(x.cleanS, 0.1, 120, DEFAULT_QUICK.cleanS),          // backend clean bounds
    cleanHz: Math.round(clamp(x.cleanHz, 82, 100000, DEFAULT_QUICK.cleanHz)),
  };
}

export function loadQuickDefaults(store: Store): QuickDefaults {
  try {
    const raw = store?.getItem(KEY);
    return raw ? normalize(JSON.parse(raw) as Partial<QuickDefaults>) : { ...DEFAULT_QUICK };
  } catch {
    return { ...DEFAULT_QUICK };
  }
}

export function saveQuickDefaults(store: Store, patch: Partial<QuickDefaults>): QuickDefaults {
  const next = normalize({ ...loadQuickDefaults(store), ...patch });
  try { store?.setItem(KEY, JSON.stringify(next)); } catch { /* private mode */ }
  return next;
}

/** Why each quick action is unavailable right now (null = available). Spit and clean park the
 *  printhead over the spittoon first, so they need control as well as Meteor. */
const PARKED = "nozzle maintenance: press DONE first";

export function quickActionState(i: { controllable: boolean; printActive: boolean; meteorReachable: boolean; spittoonMm: number | null; maintenance?: boolean }): {
  spit: string | null; clean: string | null; park: string | null; home: string | null;
} {
  if (i.maintenance) return { spit: PARKED, clean: PARKED, park: PARKED, home: PARKED };
  if (i.printActive) {
    const why = "locked during a print";
    return { spit: why, clean: why, park: why, home: why };
  }
  const control = i.controllable ? null : "take control (ARM) first";
  const meteor = i.meteorReachable ? null : "Meteor not connected";
  const park = control ?? (i.spittoonMm == null ? "spittoon position unknown" : null);
  return { spit: meteor ?? control, clean: meteor ?? control, park, home: control };
}

/** The 2026-12-11 extras. Stop motion is never locked out (stopping must always work); during a
 *  print it asks first, because stopping the axes under a running print faults it. The last three
 *  are shown only when they apply. */
export function quickExtras(i: { connected: boolean; controllable: boolean; printActive: boolean; heaterOn: boolean | null; cleanRunning: boolean; faulted: boolean; maintenance?: boolean }): {
  homeRecoater: string | null; stop: string | null; stopConfirm: string | null;
  heaterOff: boolean; cancelClean: boolean; clearFault: boolean;
} {
  const control = i.controllable ? null : "take control (ARM) first";
  return {
    homeRecoater: i.maintenance ? PARKED : i.printActive ? "locked during a print" : control,
    stop: i.connected ? null : "connect a controller first",  // like Control's STOP: never needs control
    stopConfirm: i.printActive ? "Stop all motion during the print? The print will fault where it is. Abort on the Print page is the clean way to stop a print." : null,
    heaterOff: i.heaterOn === true,
    cancelClean: i.cleanRunning,
    clearFault: i.faulted,
  };
}

/** Edit page makes the quick buttons inert (you're arranging, not operating) — except Stop motion,
 *  which must never be locked out. */
export function quickButtonDisabled(id: string, editing: boolean, reason: string | null): boolean {
  return reason != null || (editing && id !== "stop");
}

/** Remember a value as it is typed (blank or non-numeric input is ignored until it parses). */
export function rememberTyped(store: Store, field: keyof QuickDefaults, raw: string): void {
  const v = raw.trim() === "" ? NaN : Number(raw);
  if (Number.isFinite(v)) saveQuickDefaults(store, { [field]: v });
}
