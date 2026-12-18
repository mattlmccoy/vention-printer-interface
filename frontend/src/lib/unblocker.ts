/** Unblocker + waveform inspector helpers (Matt 2026-12-17). The backend is the authority (it refuses
 *  overclocked Unblocker programs and asks for a confirm elsewhere); these explain WHY on the page. */
import { ApiError } from "./api.ts";
export { detailText } from "./api.ts";

export const MAX_FIRES = 65535; // Meteor's limit per spit
export const AGITATE_MAX_HZ = 5000; // Xaar manual §8: idle tickle at most 5 kHz, for heat
export const NOZZLES = 2000;

export interface Overclock { message: string; freqHz: number; maxHz: number | null }

/** The overclock refusal inside an API error, or null for any other error. */
export function overclockOf(err: unknown): Overclock | null {
  if (!(err instanceof ApiError)) return null;
  const d = err.detail as { overclock?: boolean; message?: string; freq_hz?: number; max_hz?: number | null } | undefined;
  if (!d || typeof d !== "object" || !d.overclock) return null;
  return { message: d.message ?? err.message, freqHz: Number(d.freq_hz), maxHz: d.max_hz ?? null };
}

const khz = (hz: number) => `${Math.round(hz) / 1000} kHz`;
const khz2 = (hz: number) => `${(hz / 1000).toFixed(2)} kHz`;

/** The warning shown next to a frequency above the waveform's limit: what, why, what it means, what
 *  to do. null when fine or when the limit is unknown (no claim either way). */
export function overclockNote(freqHz: number, maxHz: number | null): { title: string; why: string; means: string; fix: string } | null {
  if (maxHz == null || !(freqHz > maxHz)) return null;
  return {
    title: `Overclocked: ${khz(freqHz)} is above this waveform's ${khz2(maxHz)} limit`,
    why: "Every fire plays the whole waveform, one sub-pulse per grey level. Its length sets the highest "
      + "rate (Xaar: 900000 ÷ (clock ns × 96 × (levels − 1)) kHz). Faster than that, the next fire "
      + "arrives before the last one has finished.",
    means: "The head flags overclocking, and Xaar doesn't document what it does with the extra fires. It "
      + "may skip them, so you can get fewer drops and less nozzle clearing, not more.",
    fix: `Use ${khz2(maxHz)} or less. To fire faster, use a waveform with fewer grey levels (a binary `
      + "waveform can run about 6× faster).",
  };
}

export function burstFires(burstS: number, freqHz: number): number {
  return Math.round(burstS * freqHz);
}

/** Why a burst can't run as set, or null. */
export function burstProblem(burstS: number, freqHz: number, maxHz: number | null): string | null {
  if (maxHz == null) return "This waveform's highest frequency is unknown: enter its clock period (SCLK) in the waveform inspector first.";
  if (freqHz > maxHz) return `overclocked: ${khz(freqHz)} is above this waveform's ${khz2(maxHz)} limit.`;
  const n = burstFires(burstS, freqHz);
  if (n < 1 || n > MAX_FIRES) return `${n.toLocaleString("en-US")} fires per burst: Meteor takes 1 to ${MAX_FIRES.toLocaleString("en-US")} per spit, so shorten the burst.`;
  return null;
}

/** Voltage steps for R1/R2: the print voltage, 23, 25, then the head's limit, never above it. */
export function voltageSteps(printV: number, cap: number | null): number[] {
  if (cap == null) return [printV];
  const out = [printV, ...[23, 25].filter((v) => v > printV && v < cap)];
  if (cap > printV) out.push(cap);
  return out;
}

/** Ink per burst in mL (fires × 2000 nozzles × drop pL × sub-drops). Multi-level: 1..levels−1. */
export function inkEstimate(fires: number, levels: number | null, dropPl = 6): { lo: number; hi: number } {
  const one = (fires * NOZZLES * dropPl) / 1e9;
  const top = Math.max(1, (levels ?? 2) - 1);
  const r = (x: number) => Math.round(x * 1000) / 1000;
  return { lo: r(one), hi: r(one * top) };
}

export function agitateHz(hz: number): number {
  return Math.max(82, Math.min(AGITATE_MAX_HZ, Math.round(hz)));
}

export type SlotKind = "print" | "binary" | "three";
export interface Preset { key: string; label: string; slotKind: SlotKind; freqHz: number; raiseVoltage: boolean; why: string }

export const UNBLOCKER_PRESETS: Preset[] = [
  { key: "R1", label: "R1 · print waveform, hard", slotKind: "print", freqHz: 7000, raiseVoltage: true,
    why: "Your print waveform at 7.0 kHz (just under its 7.1 kHz limit), with the voltage stepped up. "
      + "More voltage pushes harder on the ink in each nozzle. No MetPrint restart needed." },
  { key: "R2", label: "R2 · binary waveform (main)", slotKind: "binary", freqHz: 44000, raiseVoltage: true,
    why: "A 2-level library waveform at 44 kHz. Every fire is a full pulse (no doubt about which drop "
      + "size a spit uses), about 6× as many fires per second. Needs that waveform in a cfg slot (one "
      + "MetPrint restart)." },
  { key: "R2b", label: "R2b · 3-level fallback", slotKind: "three", freqHz: 22000, raiseVoltage: true,
    why: "A 3-level library waveform at 22 kHz, if the binary one jets badly with this ink." },
  { key: "R0", label: "R0 · control (plain spit)", slotKind: "print", freqHz: 7000, raiseVoltage: false,
    why: "Plain spitting on the print waveform at print voltage. You've found this isn't enough on its "
      + "own; it's kept as a baseline to compare against." },
];

/** "Load waveform…": the picked files (names) -> which is the .txt and which its .plt palette. */
export function pairWaveformFiles(names: string[]): { txt: number | null; plt: number | null; error: string | null } {
  const lower = names.map((n) => n.toLowerCase());
  const txts = lower.flatMap((n, i) => (n.endsWith(".txt") ? [i] : []));
  const plts = lower.flatMap((n, i) => (n.endsWith(".plt") ? [i] : []));
  if (txts.length === 0) return { txt: null, plt: null, error: "Pick the waveform's .txt file (and its .plt palette beside it)." };
  if (txts.length > 1 || plts.length > 1) return { txt: null, plt: null, error: "Pick one waveform at a time: its .txt and its .plt." };
  const plt = plts[0] ?? null;
  if (plt != null && lower[plt].replace(/\.plt$/, "") !== lower[txts[0]].replace(/\.txt$/, "")) {
    return { txt: null, plt: null, error: "The .txt and .plt must have the same name." };
  }
  return { txt: txts[0], plt, error: null };
}

export const UNBLOCK = { hz: 44000, bursts: 5, burstS: 1.4, restS: 5 } as const;

/** What one press of UNBLOCK will do, in one line (null = no binary waveform loaded yet). */
export function unblockSummary(w: { slot: number; id: string | null; maxHz: number; cap: number | null } | null): string | null {
  if (!w) return null;
  const hz = Math.min(UNBLOCK.hz, Math.floor((w.maxHz * 0.94) / 100) * 100);
  const ink = inkEstimate(burstFires(UNBLOCK.burstS, hz), 2).lo * UNBLOCK.bursts;
  return `Waveform #${w.slot}${w.id ? ` ${w.id}` : ""} · ${hz / 1000} kHz · ${UNBLOCK.bursts} × ${UNBLOCK.burstS} s bursts, ${UNBLOCK.restS} s rests`
    + ` · each head at its limit${w.cap != null ? ` (${w.cap} V)` : ""} · ≈ ${ink.toFixed(1)} mL`;
}
