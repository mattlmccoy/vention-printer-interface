/** Nozzle spitting fields as the print-settings panel edits them: the prime before a pass
 *  (spit_count × prime_repeats, spit_settle_s apart) and the keep-wet spits between layers
 *  (interlayer_spit_count every spit_interval_s). Missing fields read as the shipped defaults. */
export interface SpitDraft {
  spit_count: number;
  prime_repeats: number;
  spit_settle_s: number;
  interlayer_spit_count: number;
  spit_interval_s: number;
}

const num = (v: unknown, fb: number): number => (typeof v === "number" && Number.isFinite(v) ? v : fb);

export function readSpitting(plan: Record<string, unknown>): SpitDraft {
  return {
    spit_count: num(plan.spit_count, 1500),
    prime_repeats: num(plan.prime_repeats, 1),
    spit_settle_s: num(plan.spit_settle_s, 0.2),
    interlayer_spit_count: num(plan.interlayer_spit_count, 1500),
    spit_interval_s: num(plan.spit_interval_s, 2.5),
  };
}
