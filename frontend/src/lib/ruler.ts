/** Placement ruler (Settings › Calibration › Placement): the operator reads which printed tick sits
 *  in the middle of the cylinder, optionally both edges too; this turns those taps into the one
 *  value to save. The paper and the screen ruler run -80..+80 mm. */

export const RULER = { min: -80, max: 80 } as const;
/** How far the middle tap and the edges' midpoint may differ, and the edge-to-edge width from the
 *  cylinder, before the operator is asked (mm). */
export const AGREE_MM = 2;
export const WIDTH_TOL_MM = 2;

export interface Picks { middle: number | null; left: number | null; right: number | null }

export interface PickResult {
  value: number | null;
  source: "middle" | "edges" | null;
  needsChoice: boolean;
  recommend?: "edges" | "middle";
  edgeMid?: number;
  width?: number;
  widthOk?: boolean;
  disagree?: number;
}

export function resolvePick(p: Picks, diameter: number): PickResult {
  if (p.left == null || p.right == null) {  // one edge can't give the middle
    return p.middle == null ? { value: null, source: null, needsChoice: false }
      : { value: p.middle, source: "middle", needsChoice: false };
  }
  const edgeMid = (p.left + p.right) / 2;
  const width = Math.abs(p.right - p.left);
  const widthOk = Math.abs(width - diameter) <= WIDTH_TOL_MM;
  const base = { edgeMid, width, widthOk };
  if (p.middle == null) return { ...base, value: edgeMid, source: "edges", needsChoice: false };
  const disagree = Math.abs(edgeMid - p.middle);
  if (disagree <= AGREE_MM) return { ...base, disagree, value: edgeMid, source: "edges", needsChoice: false };
  return { ...base, disagree, value: null, source: null, needsChoice: true, recommend: widthOk ? "edges" : "middle" };
}

const mm = (v: number) => `${Number(Math.abs(v).toFixed(1))} mm`;

/** Tick +v at the cylinder's center means the ruler's 0 (where jobs are centered now) sits v mm to
 *  its left. Without a saved placement there is no "now" to compare with. */
export function landsText(value: number, predicted: boolean): string {
  if (!predicted) return "Saving sets the placement from this ruler";
  if (Math.abs(value) < 0.05) return "Jobs land in the center";
  return `Jobs land ${mm(value)} ${value > 0 ? "left" : "right"} of center`;
}

export function nearestTick(x: number): number {
  return Math.min(RULER.max, Math.max(RULER.min, Math.round(x)));
}

export const fmtTick = (v: number | null) => (v == null ? "—" : v > 0 ? `+${v}` : v < 0 ? `−${Math.abs(v)}` : "0");

/** While a ruler waits to be read, a faulted or stopped print can only be the ruler's own: say so
 *  (with the operator's reason) instead of asking to read a blank page. */
export function rulerPrintProblem(state: string, reason: string): string | null {
  if (state !== "fault" && state !== "aborted") return null;
  return `The ruler didn't print: ${reason.trim() || "the print was stopped"}`;
}
