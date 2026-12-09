/** Analysis › Print check: where binder actually landed vs the layer's slice (GET
 *  /api/analysis/{run}/print-check). Coverage per layer and per Meteor swath, and streaks along the
 *  scan where a nozzle group didn't print. */
export type PrintCheckStreak = { y_mm: number; width_mm: number; coverage: number; job_px: [number, number] };
export type PrintCheckSwath = {
  index: number; y0_mm: number; y1_mm: number; reverse: boolean; printed_by_meteor: boolean;
  expected: boolean; coverage: number | null; flag: "low" | null;
};
export type PrintCheckReport = {
  status: "ok" | "no_capture" | "no_calibration" | "empty_layer" | string;
  message?: string;
  run?: string; layer?: number; cad_layer?: number; folder?: string; has_swaths?: boolean;
  verdict?: "good" | "check" | "bad";
  coverage?: number; overspray?: number; iou?: number; used_pre_jet?: boolean;
  orientation?: { rot90: number; flip: boolean };
  streaks?: PrintCheckStreak[]; swaths?: PrintCheckSwath[]; mm_per_px?: number;
};
export type PrintCheckSummary = {
  run: string; folder: string;
  layers: { layer: number; cad_layer: number | null; status: string; verdict: string | null;
    coverage: number | null; overspray: number | null; streaks: number; low_swaths: number }[];
};

const VERDICT: Record<string, string> = { good: "printed as planned", check: "check this layer", bad: "under-printed" };
const STATUS: Record<string, string> = {
  no_calibration: "no bed calibration", no_capture: "no photo", empty_layer: "nothing to print",
  not_visible: "no binder visible",
};

export function verdictLabel(verdict?: string | null, status?: string): string {
  if (verdict && VERDICT[verdict]) return VERDICT[verdict];
  return (status && STATUS[status]) || status || "—";
}

export function pct(v: number | null | undefined): string {
  return v == null ? "—" : `${Math.round(v * 100)}%`;
}

export function streakText(s: PrintCheckStreak): string {
  return `${s.y_mm.toFixed(1)} mm across the scan, ${s.width_mm.toFixed(1)} mm wide `
    + `(image rows ${s.job_px[0]}–${s.job_px[1]}), ${pct(s.coverage)} printed`;
}

export function printCheckUrl(base: string, run: string, layer: number, folder: string): string {
  return `${base}/api/analysis/${encodeURIComponent(run)}/print-check.png?layer=${layer}&folder=${encodeURIComponent(folder)}`;
}
