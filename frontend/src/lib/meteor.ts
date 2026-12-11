/** Pure helpers for the Meteor control page (backend control/meteor_service.py, api/meteor_routes.py). */

export type SpitMode = "idle" | "queue" | "paused" | "blocked";

/** What the Spit button does for the current print state:
 *  idle   – spit now (optionally park the printhead over the spittoon first)
 *  queue  – print running under Meteor control: confirm, then spit at the next spittoon stop
 *  paused – print paused: confirm, then spit now if the head is already over the spittoon
 *  blocked – print running WITHOUT Meteor control: no safe window, pause first. */
export function spitMode(printState: string | null | undefined, meteorControl: boolean): SpitMode {
  if (printState === "running") return meteorControl ? "queue" : "blocked";
  if (printState === "paused") return "paused";
  return "idle";
}

/** Labels for the per-head HeadVoltages entries Meteor reports (Setup → Voltage Adjustment). The
 *  Xaar 2002 string is "Vhead,rowA,rowB,rowC,rowD,…" (verified live: 26.0,0.8,1.1,1.8,1.6,0,0,0). */
export function voltageLabels(headType: string, n: number): string[] {
  const xaar = ["head voltage (V)", "row A adj (V)", "row B adj (V)", "row C adj (V)", "row D adj (V)"];
  const known = headType === "Xaar200X" ? xaar : ["entry 1"];
  return Array.from({ length: n }, (_, i) => known[i] ?? `entry ${i + 1}`);
}

/** "26.0,0.8,,1.8" -> [26, 0.8, null, 1.8]; blank entries mean "use existing". */
export function parseVoltages(s: string): Array<number | null> {
  if (!s.trim()) return [];
  return s.split(",").map((x) => (x.trim() === "" || !Number.isFinite(Number(x)) ? null : Number(x)));
}

export function formatVoltages(v: Array<number | null>): string {
  return v.map((x) => (x == null ? "" : String(Math.round(x * 1000) / 1000))).join(",");
}

export interface MissingNozzle { head: number; nozzle: number }

/** MissingNozzles plane string "1:50,2:2300" -> [{head:1,nozzle:50},{head:2,nozzle:2300}]. Junk is
 *  dropped (the backend/Meteor are the authority). */
export function parseMissing(s: string): MissingNozzle[] {
  return s.split(",").map((t) => t.trim()).filter(Boolean).flatMap((t) => {
    const [h, n] = t.split(":").map(Number);
    return Number.isInteger(h) && Number.isInteger(n) && h > 0 && n > 0 ? [{ head: h, nozzle: n }] : [];
  });
}

export function formatMissing(list: MissingNozzle[]): string {
  const seen = new Set<string>();
  return list
    .filter((m) => { const k = `${m.head}:${m.nozzle}`; if (seen.has(k)) return false; seen.add(k); return true; })
    .sort((a, b) => a.head - b.head || a.nozzle - b.nozzle)
    .map((m) => `${m.head}:${m.nozzle}`).join(",");
}

/** Spit duration at the configured tickle/spit frequency (Meteor default 8 kHz). */
export function spitDurationS(count: number, freqHz: number | null | undefined): number {
  return count / (freqHz && freqHz > 0 ? freqHz : 8000);
}

/** Meteor log prefix "[04994] 08-12-2026 11:26:11.086 [APP] *** " stripped to the message. */
export function cleanMeteorMessage(text: string): string {
  return text.replace(/^\[\d+\]\s+[\d-]+\s+[\d:.]+\s+\[[A-Z]+\]\s+(\*+\s*)?/, "").trim();
}

export interface HeadTarget { pcc: number; hdc: number; label: string }

/** Spit/clean targets: every head, then each configured (plane-assigned) HDC. */
export function headTargets(drivers: Array<{ pcc: number; hdc: number; used: boolean }>): HeadTarget[] {
  return [{ pcc: 0, hdc: 0, label: "All heads" },
    ...drivers.filter((d) => d.used).map((d) => ({ pcc: d.pcc, hdc: d.hdc, label: `HDC ${d.pcc}:${d.hdc}` }))];
}

/** Fires per nozzle for a timed clean (the backend splits it into <=1 s chunks). */
export function cleanFires(durationS: number, freqHz: number): number {
  return Math.max(1, Math.round(durationS * freqHz));
}

/** Meteor is reachable over the Remote API but this print won't drive it: VPI moves the gantry and
 *  never queues the job, so nothing jets unless someone starts it in MetIndustrial by hand. The
 *  switch lives in a collapsed drawer, so the Start card says this out loud. null = no warning. */
export function meteorOffWarning(meteor: { remote_api?: boolean } | null | undefined, meteorControl: boolean): string | null {
  if (meteorControl || !meteor?.remote_api) return null;
  return "Meteor control is off. VPI won't queue this job in MetIndustrial, so nothing jets unless you start it there yourself.";
}

/** One line per head driver for a run: which waveform and voltages the heads printed with,
 *  e.g. "HDC 1:1 · GC44-Aquinox6-7LCB · 27 V (29.1 / 29 / 28.6 / 28.4)". The per-channel numbers
 *  are the head voltage plus each channel's trim. A run whose highest ASIC drive voltage was
 *  over the printhead's limit ends with "· ⚠ 29.4 V over the 29 V limit". [] for runs recorded
 *  before this existed. */
export function runHeadsLines(heads: Array<{ pcc: number; hdc: number; waveform: string | null; head_voltage: number | null; voltage_adj: Array<number | null>; max_drive_v?: number | null; drive_limit_v?: number | null }> | null | undefined): string[] {
  if (!heads) return [];
  const n = (v: number) => String(Math.round(v * 10) / 10);
  return heads.map((h) => {
    const wf = h.waveform ? h.waveform.replace(/\.txt$/i, "").replace(/-CONFIDENTIAL$/i, "") : "waveform ?";
    const v = h.head_voltage;
    const adj = (h.voltage_adj ?? []).filter((a): a is number => typeof a === "number");
    const ch = v != null && adj.some((a) => a !== 0) ? ` (${adj.map((a) => n(v + a)).join(" / ")})` : "";
    const over = h.max_drive_v != null && h.drive_limit_v != null && h.max_drive_v > h.drive_limit_v + 1e-9
      ? ` · ⚠ ${h.max_drive_v.toFixed(2)} V over the ${h.drive_limit_v} V limit` : "";
    return `HDC ${h.pcc}:${h.hdc} · ${wf} · ${v != null ? `${n(v)} V` : "? V"}${ch}${over}`;
  });
}

/** Highest drive voltage (Vi) the Meteor page lets an HDC be set to: the head type's range,
 *  capped so no ASIC (Vi + row offset + ASIC trim) goes past the printhead's limit. */
export function headVoltageMax(rangeHi: number, drive: { max_head_voltage: number | null } | null | undefined): number {
  const cap = drive?.max_head_voltage;
  return cap != null && cap < rangeHi ? cap : rangeHi;
}

/** Why an HDC's voltage is capped below the head type's range, e.g. "max 26.6 V: row 1 runs
 *  +2.125 V offset +0.25 V trim above it, and each ASIC is limited to 29 V". null if not capped. */
export function headVoltageCapNote(rangeHi: number, drive: { limit_v: number | null; row: number | null; voffset: number; ptrim: number; max_head_voltage: number | null } | null | undefined): string | null {
  if (!drive || drive.max_head_voltage == null || drive.limit_v == null || drive.max_head_voltage >= rangeHi) return null;
  const sgn = (x: number) => `${x >= 0 ? "+" : ""}${x}`;
  const trim = drive.ptrim ? ` ${sgn(drive.ptrim)} V trim` : "";
  return `max ${drive.max_head_voltage} V: row ${drive.row} runs ${sgn(drive.voffset)} V offset${trim} above it, and each ASIC is limited to ${drive.limit_v} V`;
}
