/** Settings › Data and access › Shared settings: plain-words rows for GET /api/shared-settings.
 *  Off or unknown never reads as fine (warn tone). */
import type { SharedSettingsStatus } from "./api.ts";

const LABEL: Record<string, string> = {
  print_settings: "Print settings", priming: "Priming", limits: "Speed limits",
  camera_settings: "Camera settings", vision_calibration: "Camera calibration (active)",
  calibrations: "Placement, encoder & backlash", vision_calibrations: "Camera calibration files",
};

export interface SharedRow { item: string; label: string; detail: string; tone: "ok" | "warn" | "neutral" }

export function sharedRows(st: SharedSettingsStatus | null): SharedRow[] {
  if (!st || !st.enabled) return [];
  return Object.entries(st.items).map(([item, v]) => {
    const who = v.machine ? ` · last changed on ${v.machine}` : "";
    const tone = v.state === "in sync" ? "ok" : v.state === "not set yet" ? "neutral" : "warn";
    return { item, label: LABEL[item] ?? item, detail: v.state === "not set yet" ? v.state : `${v.state}${who}`, tone };
  });
}

export function sharedSummary(st: SharedSettingsStatus | null): { text: string; tone: "ok" | "warn" | "neutral" } {
  if (!st) return { text: "Shared settings: the operator didn't report", tone: "warn" };
  if (!st.enabled) return { text: "Not shared — no shared folder (settings stay on this computer)", tone: "warn" };
  const states = Object.values(st.items).map((v) => v.state);
  const waiting = states.filter((s) => s === "waiting for the print to end").length;
  const synced = states.filter((s) => s === "in sync").length;
  if (waiting) return { text: `Shared · ${synced} in sync · ${waiting} waiting for the print to end`, tone: "warn" };
  return { text: `Shared · ${synced} in sync`, tone: "ok" };
}
