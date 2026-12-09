/** Analysis › Nozzle check: a printed nozzle-check ladder read for dashes that never printed. */
export type NozzleCheckResult = {
  status: "ok" | "too_coarse" | "not_visible" | "no_capture" | "no_calibration" | string;
  message?: string; missing?: number[]; meteor_list?: string; checked?: number;
  unreadable_steps?: number[]; spacing_px?: number; bars_visible?: boolean; layer?: number;
  first?: number; last?: number; groups?: number; alignment_iou?: number; used_pre_jet?: boolean;
};

function pairs(s: string): string[] {
  return s.split(",").map((t) => t.trim()).filter((t) => /^\d+:\d+$/.test(t));
}

/** Meteor's current "head:nozzle" list plus the ones found, de-duplicated and sorted. */
export function mergeMissing(current: string, found: string): { list: string; added: number } {
  const have = new Set(pairs(current));
  const add = pairs(found).filter((p) => !have.has(p));
  const all = [...have, ...add].map((p) => p.split(":").map(Number) as [number, number])
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([h, n]) => `${h}:${n}`);
  return { list: [...new Set(all)].join(","), added: new Set(add).size };
}

export function checkStatusText(r: Pick<NozzleCheckResult, "status" | "message" | "missing" | "checked">): string {
  if (r.status !== "ok") return r.message || r.status;
  const miss = r.missing ?? [];
  if (miss.length === 0) return `all ${r.checked} nozzles printed a dash`;
  return `${miss.length} of ${r.checked} nozzles left no dash: ${miss.join(", ")}`;
}
