/** Per-axis speed/acceleration limits (GET/PUT /api/safety-limits). The operator clamps every move
 *  and every print phase to these; each has a hard cap the operator won't exceed (`bounds`). */
export interface LimitRow { axis: number; name: string; speed: number; speedCap: number; accel: number; accelCap: number }
export type LimitEdits = Record<string, { speed?: number; accel?: number }>;

const AXES: ReadonlyArray<[number, string]> = [[4, "recoater"], [3, "printhead"], [1, "build piston"], [2, "feed piston"]];
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const rec = (v: unknown): Record<string, unknown> => (v && typeof v === "object" ? (v as Record<string, unknown>) : {});
const cap = (v: unknown): number | null => (Array.isArray(v) ? num(v[1]) : null);

/** Rows for the axes the operator reported fully; an axis with any value missing is left out. */
export function limitRows(raw: Record<string, unknown> | null | undefined): LimitRow[] {
  if (!raw) return [];
  const sp = rec(raw.max_speed), ac = rec(raw.max_accel), b = rec(raw.bounds);
  const bs = rec(b.max_speed), ba = rec(b.max_accel);
  const rows: LimitRow[] = [];
  for (const [axis, name] of AXES) {
    const k = String(axis);
    const speed = num(sp[k]), speedCap = cap(bs[k]), accel = num(ac[k]), accelCap = cap(ba[k]);
    if (speed === null || speedCap === null || accel === null || accelCap === null) continue;
    rows.push({ axis, name, speed, speedCap, accel, accelCap });
  }
  return rows;
}

/** PUT body with only the values that changed, each clamped to its hard cap. */
export function limitsPatch(rows: LimitRow[], edits: LimitEdits): { max_speed?: Record<string, number>; max_accel?: Record<string, number> } {
  const out: { max_speed?: Record<string, number>; max_accel?: Record<string, number> } = {};
  for (const r of rows) {
    const e = edits[String(r.axis)];
    if (!e) continue;
    if (typeof e.speed === "number" && Number.isFinite(e.speed)) {
      const v = Math.min(Math.max(e.speed, 0.1), r.speedCap);
      if (v !== r.speed) (out.max_speed ??= {})[String(r.axis)] = v;
    }
    if (typeof e.accel === "number" && Number.isFinite(e.accel)) {
      const v = Math.min(Math.max(e.accel, 1), r.accelCap);
      if (v !== r.accel) (out.max_accel ??= {})[String(r.axis)] = v;
    }
  }
  return out;
}
