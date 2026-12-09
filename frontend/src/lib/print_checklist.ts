/** "Before you start" checklist for the Print tab: one row per thing that can stop a print, in the
 *  order you'd fix them, each with a plain note and (where there is one) the fix action. Built only
 *  from what the console already reads; anything unknown is a warning, never "ok". */
import type { BudgetLine } from "./feed_budget.ts";
import type { PrimeStatus } from "./print_flow.ts";

export type CheckState = "ok" | "warn" | "bad";
export type CheckAction = "save" | "prime" | "reprime";
export interface CheckRow { id: "printer" | "settings" | "bed" | "powder" | "firing"; label: string; state: CheckState; note: string; action?: CheckAction }

export interface ChecklistInput {
  planValid: boolean; reasons: string[]; dirty: boolean;
  prime: PrimeStatus | null;
  powder: BudgetLine;
  connected: boolean; controllable: boolean;
  /** a sliced job is selected (manual prints have no firing row) */
  job: boolean;
  meteor: { ready: boolean; detail: string } | null;
}

const sentence = (t: string) => (t ? t[0].toUpperCase() + t.slice(1) : t);

export function printChecklist(i: ChecklistInput): CheckRow[] {
  const rows: CheckRow[] = [];
  rows.push(!i.connected
    ? { id: "printer", label: "Printer", state: "bad", note: "Not connected. Connect the printer to start." }
    : !i.controllable
      ? { id: "printer", label: "Printer", state: "warn", note: "Read-only. Take control from the connection pill to start." }
      : { id: "printer", label: "Printer", state: "ok", note: "Connected and in control" });
  rows.push(!i.planValid
    ? { id: "settings", label: "Settings", state: "bad", note: i.reasons.join(" · ") }
    : i.dirty
      ? { id: "settings", label: "Settings", state: "warn", note: "Unsaved changes", action: "save" }
      : { id: "settings", label: "Settings", state: "ok", note: "Saved" });
  const p = i.prime;
  rows.push(!p
    ? { id: "bed", label: "Bed primed", state: "warn", note: "The operator didn't report whether the bed is primed", action: "prime" }
    : p.state === "ready"
      ? { id: "bed", label: "Bed primed", state: "ok", note: sentence(p.reason) }
      : p.state === "none"
        ? { id: "bed", label: "Bed primed", state: "bad", note: sentence(p.reason), action: "prime" }
        : { id: "bed", label: "Bed primed", state: "warn", note: sentence(p.reason), action: "reprime" });
  rows.push({ id: "powder", label: "Powder in the feed", state: i.powder.tone, note: sentence(i.powder.text) });
  if (i.job) {
    rows.push(!i.meteor
      ? { id: "firing", label: "Printhead firing", state: "warn", note: "Firing status unavailable" }
      : { id: "firing", label: "Printhead firing", state: i.meteor.ready ? "ok" : "warn", note: sentence(i.meteor.detail) });
  }
  return rows;
}
