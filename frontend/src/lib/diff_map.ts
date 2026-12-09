/** Analysis › Diff map: what changed between two bed photos (no calibration needed). */
export type DiffScoreRow = {
  layer: number; cad_layer: number | null; ref_layer: number;
  mean: number; p1: number; p99: number; p99_abs: number; changed_frac: number;
};
export type DiffScores = { run: string; stage: string; ref_stage: string | null; stages: string[]; layers: DiffScoreRow[] };

export function diffUrl(base: string, run: string, o: { layer: number; stage: string; refStage: string | null; gain: number }): string {
  const q = `layer=${o.layer}&stage=${encodeURIComponent(o.stage)}&gain=${o.gain}`
    + (o.refStage ? `&ref_stage=${encodeURIComponent(o.refStage)}` : "");
  return `${base}/api/analysis/${encodeURIComponent(run)}/diff.png?${q}`;
}

/** Bar heights (px) for the per-layer change strip, scaled to the busiest layer; at least 1 px. */
export function scoreBars(rows: DiffScoreRow[], height: number): { layer: number; h: number }[] {
  const max = Math.max(1e-6, ...rows.map((r) => r.changed_frac));
  return rows.map((r) => ({ layer: r.layer, h: Math.max(1, Math.round((r.changed_frac / max) * height)) }));
}

/** The next (dir=+1) or previous (-1) layer that has a score, staying put at the ends. */
export function stepLayer(rows: DiffScoreRow[], cur: number, dir: 1 | -1): number {
  const layers = rows.map((r) => r.layer).sort((a, b) => a - b);
  if (layers.length === 0) return cur;
  if (dir > 0) return layers.find((l) => l > cur) ?? layers[layers.length - 1];
  return [...layers].reverse().find((l) => l < cur) ?? layers[0];
}
