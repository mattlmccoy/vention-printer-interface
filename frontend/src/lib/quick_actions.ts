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
export function quickActionState(i: { controllable: boolean; printActive: boolean; meteorReachable: boolean; spittoonMm: number | null }): {
  spit: string | null; clean: string | null; park: string | null; home: string | null;
} {
  if (i.printActive) {
    const why = "locked during a print";
    return { spit: why, clean: why, park: why, home: why };
  }
  const control = i.controllable ? null : "take control (ARM) first";
  const meteor = i.meteorReachable ? null : "Meteor not connected";
  const park = control ?? (i.spittoonMm == null ? "spittoon position unknown" : null);
  return { spit: meteor ?? control, clean: meteor ?? control, park, home: control };
}
