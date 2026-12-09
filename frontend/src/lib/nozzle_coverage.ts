/** Meteor › Nozzle coverage: which head nozzles a sliced job uses (GET
 *  /api/jobs/by-folder/{folder}/nozzle-usage) and where missing nozzles hit the part. */
export type NozzleMissing = { head: number; nozzle: number; plane_nozzle: number; hits_part: boolean; layers: [number, number][] | number[][]; ink_px: number };
export type NozzleUsage = {
  job: string; folder: string; dpi: number; nozzles_per_head: number; y_offset_px: number; layer_count: number;
  used_span: [number, number] | null; swaths_needed: number; beyond_one_swath: boolean;
  layers: { layer: number; first_nozzle: number | null; last_nozzle: number | null; nozzles_used: number; ink_px: number }[];
  per_nozzle_layers: number[];
  missing: NozzleMissing[];
  missing_source: "query" | "meteor" | "none"; offset_source: string;
};

/** Down-sample per-nozzle layer counts into `bins` columns (max per bin), scaled 0..1. */
export function headBins(perNozzle: number[], nozzles: number, bins: number): number[] {
  const out = Array(bins).fill(0);
  const peak = Math.max(1, ...perNozzle);
  const n = Math.min(nozzles, perNozzle.length);
  for (let i = 0; i < n; i++) {
    const b = Math.min(bins - 1, Math.floor((i * bins) / nozzles));
    out[b] = Math.max(out[b], perNozzle[i] / peak);
  }
  return out;
}

export function usedShare(span: [number, number] | null, nozzles: number): string {
  if (!span) return "no ink in this job";
  const n = span[1] - span[0] + 1;
  return `${n} nozzles (${Math.round((100 * n) / nozzles)}% of the head)`;
}

/** "1:300, 300, junk" -> "1:300,1:300"-style clean list (bare numbers = head 1). */
export function cleanMissingInput(s: string): string {
  return s.split(",").map((t) => t.trim()).filter(Boolean).flatMap((t) => {
    const parts = t.includes(":") ? t.split(":") : ["1", t];
    const [h, n] = parts.map((x) => Number(x.trim()));
    return Number.isInteger(h) && Number.isInteger(n) && h > 0 && n > 0 ? [`${h}:${n}`] : [];
  }).join(",");
}

export function missingText(m: NozzleMissing): string {
  const who = `head ${m.head} nozzle ${m.nozzle}`;
  if (!m.hits_part) return `${who} is outside the part on every layer`;
  const r = m.layers.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
  return `${who} hits the part on layers ${r}`;
}
