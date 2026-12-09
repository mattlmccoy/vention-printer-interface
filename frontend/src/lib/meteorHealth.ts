/** Pure helpers for the Meteor "Head health" and "Live swaths" tabs. */

export interface TempPoint { t: number; temps: Record<string, number> }
export interface Bar { t: number; temp: number | null; pct: number }
export interface SwathRow {
  index: number; reverse: boolean; y_px: number | null; start_px: number | null; length_px: number | null;
  loaded: boolean; printed: boolean; state: "printed" | "loaded" | "waiting";
}

/** Bucket one head's temperature history into `n` bars over the last `spanS` seconds (newest
 *  right). Heights are scaled so the axis spans [lo, hi], widened to include the alarm limit. */
export function tempBars(history: TempPoint[], key: string, now: number, opts: { n?: number; spanS?: number; limit?: number | null } = {}): { bars: Bar[]; lo: number; hi: number } {
  const n = opts.n ?? 60, span = opts.spanS ?? 3600;
  const start = now - span, step = span / n;
  const sums = new Array<number>(n).fill(0), counts = new Array<number>(n).fill(0);
  for (const p of history) {
    const v = p.temps[key];
    if (typeof v !== "number" || p.t < start || p.t > now) continue;
    const i = Math.min(n - 1, Math.floor((p.t - start) / step));
    sums[i] += v; counts[i] += 1;
  }
  const vals = sums.map((s, i) => (counts[i] ? s / counts[i] : null));
  const known = vals.filter((v): v is number => v != null);
  if (opts.limit != null) known.push(opts.limit);
  let lo = known.length ? Math.min(...known) : 20, hi = known.length ? Math.max(...known) : 40;
  lo = Math.floor(lo - 2); hi = Math.ceil(hi + 2);
  const range = Math.max(1, hi - lo);
  return {
    lo, hi,
    bars: vals.map((v, i) => ({ t: start + (i + 0.5) * step, temp: v, pct: v == null ? 0 : Math.round(((v - lo) / range) * 100) })),
  };
}

/** Where `value` sits on the bar chart's axis, in % from the bottom (for the alarm line). */
export function axisPct(value: number, lo: number, hi: number): number {
  return Math.max(0, Math.min(100, ((value - lo) / Math.max(1, hi - lo)) * 100));
}

export function ago(now: number, t: number | null | undefined): string {
  if (t == null) return "never";
  const s = Math.max(0, Math.round(now - t));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return `${Math.round(s / 3600)} h ago`;
}

export function fmtHz(hz: number | null | undefined): string {
  if (hz == null) return "—";
  return hz >= 1000 ? `${(hz / 1000).toFixed(2)} kHz` : `${Math.round(hz)} Hz`;
}

export function swathProgress(swaths: SwathRow[], required: number | null): { printed: number; total: number; pct: number; current: number | null } {
  const total = Math.max(required ?? 0, swaths.length);
  const printed = swaths.filter((s) => s.printed).length;
  const cur = swaths.find((s) => s.loaded && !s.printed);
  return { printed, total, pct: total ? Math.round((printed / total) * 100) : 0, current: cur ? cur.index : null };
}

/** "1:1:1" -> "PCC1 · HDC1 · head 1". */
export function headLabel(key: string): string {
  const [pcc, hdc, head] = key.split(":");
  return `PCC${pcc} · HDC${hdc} · head ${head}`;
}
