/** Meteor's encoder against the printhead gantry: types and formatting shared by the live card
 *  (Meteor › Live swaths) and the run report (Runs). */

export interface EncoderCalibration {
  mm_per_px: number; scale_ppm: number; lag_ms: number; backlash_mm: number | null;
  rms_mm: number; span_mm: number; pairs: number; source: string; saved_at: number;
}

export interface EncoderFit {
  mm_per_px: number; scale_ppm: number; scale_fitted: boolean; lag_ms: number; rms_mm: number;
  p95_mm: number; span_mm: number; pairs: number; drift_mm: number; backlash_mm: number | null;
  window_s: number;
}

export interface EncoderLive {
  state: "off" | "stopped" | "waiting" | "sampling" | "error";
  error: string | null;
  period_s?: number;
  rate_hz?: number | null;
  update_dt_s?: number | null;
  frame?: "calibrated" | "live fit" | "encoder counts";
  calibration?: EncoderCalibration | null;
  encoder?: {
    x_px: number; freq_hz: number | null; pd_count: number | null; age_s: number; travel_mm: number;
    epochs: number; fire_speed_mm_s: number | null; speed_mm_s?: number; accel_mm_s2?: number;
    smoothing_s?: number; pos_mm?: number;
  };
  gantry?: { axis: number; pos_mm: number; speed_mm_s: number | null; age_s: number };
  fit?: EncoderFit | null;
  fit_reason?: string;
  history?: {
    encoder: { t: number; v: number }[]; gantry: { t: number; v: number }[];
    residual: { t: number; mm: number }[];
  };
}

export interface EncoderPass {
  t0: number; t1: number; direction: number; start_mm: number; end_mm: number;
  cruise_enc_mm_s: number; cruise_gantry_mm_s: number | null; speed_error_pct: number | null;
  peak_accel_mm_s2: number; peak_decel_mm_s2: number; resid_rms_mm: number | null;
}

export interface EncoderPositionBin {
  pos_mm: number; n: number; median_mm: number;
  fwd_mm: number | null; fwd_n: number; back_mm: number | null; back_n: number;
}

export interface EncoderSummary {
  mm_per_px: number; scale_ppm: number; scale_fitted: boolean; direction: "same" | "inverted";
  offsets_mm: Record<string, number>; lag_ms: number; lag_fitted: boolean; backlash_fitted: boolean;
  rms_mm: number; p95_mm: number; max_mm: number; pairs: number; trimmed: number; span_mm: number;
  error_over_span_mm: number; backlash_mm: number | null;
  scale_se_ppm?: number | null; backlash_se_mm?: number | null; backlash_significant?: boolean;
  backlash_method?: string | null;
  speed_rms_mm_s?: number; speed_bias_mm_s?: number; peak_speed_mm_s?: number;
  peak_accel_mm_s2?: number; smoothing_s?: number;
}

export type EncoderStatus = "ok" | "no_encoder" | "no_gantry" | "no_overlap" | "no_motion";

export interface EncoderReport {
  run: string; status: EncoderStatus; encoder_samples: number; gantry_samples: number;
  nominal_mm_per_px: number; epochs?: number; update_dt_s?: number | null;
  summary?: EncoderSummary;
  error_by_position?: EncoderPositionBin[];
  fire_frequency?: { ratio_median: number; n: number; spread_pct: number } | null;
  meteor_ratio?: { current: { multiplier: number; divider: number };
    suggested: { multiplier: number; divider: number }; residual_ppm: number };
  passes?: EncoderPass[];
  residual_series?: { t: number; pos_mm: number; resid_mm: number }[];
  gantry_speed_series?: { t: number; v: number }[];
  encoder_series?: { t: number; v: number; a: number }[];
  calibration: EncoderCalibration | null;
  pd?: { n: number; forward?: PdGroup; backward?: PdGroup } | null;
}

export interface PdGroup {
  n: number; method: string; position_mm: number; uncertainty_mm: number | null;
  lo_mm?: number; hi_mm?: number; mid_spread_mm: number; inconsistent_by_mm?: number;
}

/** Why a run has no encoder report, in the operator's words. */
export function statusText(s: EncoderStatus): string {
  switch (s) {
    case "ok": return "";
    case "no_encoder": return "No encoder record in this run. Runs record Meteor's encoder from this version on, while the operator is connected to Meteor.";
    case "no_gantry": return "No printhead-gantry samples in this run (the controller wasn't connected, or the axis wasn't referenced).";
    case "no_overlap": return "The encoder and gantry records don't overlap in time.";
    case "no_motion": return "The encoder never moved in this run.";
  }
}

const isNum = (v: number | null | undefined): v is number => v != null && Number.isFinite(v);

export const fmtMm = (v: number | null | undefined, d = 3) => (isNum(v) ? `${v.toFixed(d)} mm` : "—");
export const fmtSpeed = (v: number | null | undefined) => (isNum(v) ? `${v.toFixed(1)} mm/s` : "—");
export const fmtAccel = (v: number | null | undefined) => (isNum(v) ? `${Math.round(v).toLocaleString()} mm/s²` : "—");
export const fmtMs = (v: number | null | undefined) => (isNum(v) ? `${v >= 0 ? "+" : ""}${v.toFixed(0)} ms` : "—");
export const fmtPpm = (v: number | null | undefined) =>
  (isNum(v) ? `${v >= 0 ? "+" : ""}${Math.abs(v) >= 1000 ? `${(v / 1e4).toFixed(2)} %` : `${v.toFixed(0)} ppm`}` : "—");

/** How the two scales disagree, as a plain sentence. */
export function scaleSentence(s: EncoderSummary): string {
  if (!s.scale_fitted) return "Not enough travel to measure the scale (needs 50 mm); nominal 720 dpi assumed.";
  const over = s.error_over_span_mm;
  if (Math.abs(s.scale_ppm) < 50) return `The two agree on distance to ${fmtPpm(s.scale_ppm)} — ${fmtMm(Math.abs(over), 2)} over the ${s.span_mm.toFixed(0)} mm travelled.`;
  const longer = s.scale_ppm > 0;
  return `One encoder pixel covers ${fmtPpm(s.scale_ppm)} ${longer ? "more" : "less"} gantry travel than 720 dpi: ${fmtMm(Math.abs(over), 2)} over the ${s.span_mm.toFixed(0)} mm travelled.`;
}

/** Red/amber/green for an RMS disagreement in mm. */
export function agreementLevel(rmsMm: number): "ok" | "warn" | "err" {
  if (rmsMm <= 0.1) return "ok";
  if (rmsMm <= 0.3) return "warn";
  return "err";
}

/** A scaled SVG polyline path for (x, y) points inside a box. */
export function linePath(points: { x: number; y: number }[], box: { x0: number; x1: number; y0: number; y1: number },
  dom: { xMin: number; xMax: number; yMin: number; yMax: number }): string {
  const sx = (x: number) => box.x0 + ((x - dom.xMin) / (dom.xMax - dom.xMin || 1)) * (box.x1 - box.x0);
  const sy = (y: number) => box.y1 - ((y - dom.yMin) / (dom.yMax - dom.yMin || 1)) * (box.y1 - box.y0);
  let d = "";
  let pen = false;
  for (const p of points) {
    if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) { pen = false; continue; }
    d += `${pen ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`;
    pen = true;
  }
  return d;
}

/** A symmetric-ish y domain padded 10 %, never zero-height, optionally forced to include zero. */
export function yDomain(values: number[], includeZero = true, minHalf = 0): { yMin: number; yMax: number } {
  const v = values.filter(Number.isFinite);
  let lo = v.length ? Math.min(...v) : 0;
  let hi = v.length ? Math.max(...v) : 0;
  if (includeZero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
  if (hi - lo < 2 * minHalf) { const c = (hi + lo) / 2; lo = c - minHalf; hi = c + minHalf; }
  if (hi === lo) { hi += 1; lo -= 1; }
  const pad = (hi - lo) * 0.1;
  return { yMin: lo - pad, yMax: hi + pad };
}

export interface SweepPlanInfo {
  from_mm: number; to_mm: number; speeds: number[]; reps: number; stops: number; dwell_s: number;
  accel: number; restore_speed: number; restore_accel: number; est_s?: number; error?: string;
}

export interface SweepSnapshot {
  state: "idle" | "running" | "analyzing" | "done" | "cancelled" | "error";
  progress: { done: number; total: number };
  leg: { kind: "start" | "pass" | "step"; speed: number; target_mm: number; dwell_s: number } | null;
  plan: SweepPlanInfo; est_s: number; started_at: number | null; ended_at: number | null;
  error: string | null; result: EncoderReport | null; saved: string | null;
}

export interface SweepStatus {
  problems: string[]; dock_mm: number; dock_tol_mm: number; defaults: SweepPlanInfo;
  sweep: SweepSnapshot | null;
}

/** "2 min 30 s" / "45 s". */
export function fmtDuration(s: number | null | undefined): string {
  if (s == null || !Number.isFinite(s)) return "—";
  const t = Math.max(0, Math.round(s));
  return t >= 60 ? `${Math.floor(t / 60)} min${t % 60 ? ` ${t % 60} s` : ""}` : `${t} s`;
}
