/** Image placement: where the selected job prints in the build cylinder (Meteor's Image X). */

export interface PlacementGeometry {
  pd_to_edge_mm: number | null; cylinder_diameter_mm: number; pd_gantry_mm: number | null;
  edge_gantry_mm: number | null; edge_derived?: boolean; pd_to_edge_derived?: boolean;
  pd_gantry_source: string | null; source: string | null; saved_at: number | null;
}

export interface PlacementPlan {
  job: string | null; cylinder_diameter_mm: number; bbox_x_mm: number | null; bbox_y_mm: number | null;
  scale_ppm: number; problems: string[]; warnings?: string[];
  trigger?: PlacementTrigger; origin_to_edge_mm?: number;
  default_part_x_mm?: number; part_x_mm?: number; centred?: boolean; fit_problems?: string[];
  image_x?: { true_mm: number; meteor_mm: number; scale_ppm: number };
}

export type PlacementTrigger = { mode: "software"; park_mm: number } | { mode: "sensor" };

export type BedLayout = "standard" | "flipped";

/** A ruler printed and waiting to be read (POST /api/placement/ruler/print). */
export interface PendingRuler {
  folder: string; layout: BedLayout; predicted: boolean; cylinder_diameter_mm: number;
  image_x_meteor_mm: number; before_mm: number; printed_at: number;
}

export interface PlacementStatus {
  geometry: PlacementGeometry;
  /** The bed layout in use, each layout's calibration, and a ruler waiting to be read. Older
   *  operators (before 0.56.0) send none of these. */
  layout?: BedLayout;
  layouts?: Record<BedLayout, { calibrated: boolean; source: string | null; saved_at: number | null }>;
  ruler?: PendingRuler | null;
  warning?: string;
  history: { changes: Record<string, unknown>; result: PlacementGeometry }[];
  auto: boolean;
  trigger: PlacementTrigger;
  plan: PlacementPlan;
  meteor: { x_mm?: number; y?: string; error?: string };
  scale_ppm: number;
  applied?: { before_mm: number; after_mm: number; part_x_mm: number };
}

export type GeometryBody =
  | { method: "manual"; pd_to_edge_mm: number }
  | { method: "manual"; edge_gantry_mm: number }
  | { method: "reference"; measured_part_x_mm: number; image_x_mm?: number }
  | { method: "test"; commanded_part_x_mm: number; measured_part_x_mm: number }
  | { method: "jog" };

/** The cylinder seen from above, scan running left to right: the bore, the part's footprint
 *  (centered across the scan), and the leading edge where the distances start. */
export function diagram(dia: number, bx: number, by: number, partX: number, size = 220) {
  const pad = 14;
  const s = (size - 2 * pad) / dia;
  const r = (dia / 2) * s;
  const cx = pad + r, cy = pad + r;
  return {
    size, circle: { cx, cy, r },
    part: { x: pad + partX * s, y: cy - (by / 2) * s, w: bx * s, h: by * s },
    edgeX: pad,
  };
}

/** Image X shown as Meteor will hold it (two decimals, the way it stores it). */
export const fmtImageX = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "—" : `${v.toFixed(2)} mm`);

/** Whether Meteor already holds the Image X this job needs (to Meteor's 0.01 mm). */
export function meteorMatches(st: PlacementStatus): boolean | null {
  const want = st.plan.image_x?.meteor_mm;
  const have = st.meteor.x_mm;
  if (want == null || have == null) return null;
  return Math.abs(Math.round(want * 100) / 100 - have) < 0.005;
}


/** The one line Print shows for the job's placement: where the part LANDS with Meteor's own
 *  Image X (set in MetIndustrial; VPI never writes it, 2026-12-15), against where it should be,
 *  and the Image X that would put it there. */
export function placementLine(st: PlacementStatus): { text: string; tone: "ok" | "warn" | "bad" } {
  const soft = st.trigger.mode === "software";
  const cal = soft ? st.geometry.edge_gantry_mm : st.geometry.pd_to_edge_mm;
  if (cal == null) return { text: "not calibrated — Settings › Calibration › Placement", tone: "warn" };
  const p = st.plan;
  if ((p.fit_problems?.length ?? 0) > 0) return { text: p.fit_problems![0], tone: "bad" };
  const kind = p.centred ? "centered" : "placed";
  const want = p.part_x_mm, ix = p.image_x, have = st.meteor.x_mm;
  if (want == null || ix == null || have == null) return { text: `${kind} · ${want != null ? want.toFixed(1) : "—"} mm in`, tone: "ok" };
  // Meteor's Image X counts encoder pixels; true mm = meteor mm × (1 + scale)
  const landed = want + have * (1 + (ix.scale_ppm ?? 0) * 1e-6) - ix.true_mm;
  const off = landed - want;
  if (Math.abs(off) < 0.5) return { text: `${kind} · lands ${landed.toFixed(1)} mm in, as planned`, tone: "ok" };
  return { text: `${kind} · lands ${landed.toFixed(1)} mm in, ${Math.abs(off).toFixed(1)} mm ${off > 0 ? "late" : "early"} — Image X ${fmtImageX(ix.meteor_mm)} in MetIndustrial would put it there`, tone: "warn" };
}
