/** Meteor page tabs, grouped by what the operator does (was Live / Operate / Health / Nozzles / Setup). */
export type MeteorTab = "printing" | "nozzles" | "heads" | "setup";
export const METEOR_TABS: Array<[MeteorTab, string]> = [["printing", "Printing"], ["nozzles", "Nozzles"], ["heads", "Heads"], ["setup", "Setup"]];

// Where each pre-regroup tab's main content went.
const OLD = new Map<string, MeteorTab>([["live", "printing"], ["operate", "nozzles"], ["health", "heads"]]);

/** The tab a key opens: current keys as is, old keys where their content moved, anything else Printing. */
export function meteorTab(key: string | null | undefined): MeteorTab {
  if (key && METEOR_TABS.some(([k]) => k === key)) return key as MeteorTab;
  return (key && OLD.get(key)) || "printing";
}
