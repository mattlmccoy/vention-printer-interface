/** Live one-line status for each Settings row, from data the console already loads (existing GET
 *  endpoints only). Unknown never looks healthy: a missing or failed source falls back to the row's
 *  plain description, neutral tone. */
import type { CalibrationSummary } from "./calibration_history.ts";
import type { Drive, Health, RemoteStatus, SharedSettingsStatus } from "./api.ts";
import { SETTINGS_ITEMS, type SettingsKey } from "./settings_groups.ts";
import { labPc, localOperator, newestVersion, operatorBehind, type RelayInfo } from "./update.ts";
import type { PlacementStatus } from "./placement.ts";
import { cleanNum } from "./format.ts";
import { sharedSummary } from "./shared_settings.ts";

export type Tone = "ok" | "warn" | "neutral";
export interface RowStatus { text: string; tone: Tone }

export interface SettingsSources {
  plan?: Record<string, unknown> | null;
  remote?: Pick<RemoteStatus, "state"> | null;
  calibrations?: CalibrationSummary[] | null;
  drives?: Drive[] | null;
  health?: Pick<Health, "version" | "build"> | null;
  /** Set when the operator is a `vpi-serve --relay`: then `health` is the lab PC's. */
  relay?: RelayInfo | null;
  siteVersion: string;
  siteBuild: string;
  /** Latest release on GitHub (null/absent when unknown). */
  latest?: string | null;
  /** Placement in the cylinder (GET /api/placement); only geometry + trigger are read. */
  placement?: Pick<PlacementStatus, "geometry" | "trigger"> | null;
  /** Per-axis limits (GET /api/safety-limits); only max_speed is read for the row. */
  limits?: { max_speed?: Record<string, unknown> } | null;
  /** GET /api/shared-settings. */
  shared?: SharedSettingsStatus | null;
}

const describe = (key: SettingsKey): RowStatus => ({ text: SETTINGS_ITEMS.find((i) => i.key === key)!.sub, tone: "neutral" });
const day = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }) : null;
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const active = (s: SettingsSources) => s.calibrations?.find((c) => c.active) ?? null;

export function rowStatus(key: SettingsKey, s: SettingsSources): RowStatus {
  switch (key) {
    case "shared": {
      if (s.shared === undefined) return describe(key);
      const sum = sharedSummary(s.shared);
      return { text: sum.text, tone: sum.tone === "ok" ? "ok" : sum.tone === "warn" ? "warn" : "neutral" };
    }
    case "limits": {
      const rc = num(s.limits?.max_speed?.["4"]), ph = num(s.limits?.max_speed?.["3"]);
      return rc != null && ph != null ? { text: `Recoater ${cleanNum(rc)} · printhead ${cleanNum(ph)} mm/s`, tone: "neutral" } : describe(key);
    }
    case "pistons": {
      const feed = num(s.plan?.feed_piston_max_mm), build = num(s.plan?.build_piston_max_mm);
      return feed != null && build != null ? { text: `Feed ${feed.toFixed(1)} · build ${build.toFixed(1)} mm`, tone: "neutral" } : describe(key);
    }
    case "calib": {
      if (!s.calibrations) return describe(key);
      const a = active(s);
      return a ? { text: `Active since ${day(a.saved_at) ?? "—"}`, tone: "ok" } : { text: "No active calibration", tone: "warn" };
    }
    case "validate": {
      const a = active(s);
      if (!a) return describe(key);
      const l = a.validation?.latest;
      if (!l || a.validation.status === "none") return { text: "Not validated", tone: "warn" };
      const worst = num(l.max_mm), target = num(l.target_mm);
      const text = `${worst != null ? worst.toFixed(3) : "—"} mm worst${target != null ? ` · target ${target}` : ""}`;
      return { text, tone: a.validation.status === "passed" ? "ok" : "warn" };
    }
    case "placement": {
      if (!s.placement) return describe(key);
      const g = s.placement.geometry;
      const soft = s.placement.trigger.mode === "software";
      const v = soft ? g.edge_gantry_mm : g.pd_to_edge_mm;
      if (v == null) return { text: "Not calibrated", tone: "warn" };
      return { text: soft ? `Calibrated · edge at ${cleanNum(v)} mm` : `Calibrated · ${cleanNum(v)} mm`, tone: "ok" };
    }
    case "history":
      return s.calibrations ? { text: `${s.calibrations.length} saved`, tone: "neutral" } : describe(key);
    case "offload":
      if (!s.drives) return describe(key);
      return s.drives.length ? { text: `${s.drives.map((d) => d.name).join(", ")} connected`, tone: "ok" } : { text: "No run drive connected", tone: "warn" };
    case "remote":
      if (!s.remote) return describe(key);
      return s.remote.state === "running" ? { text: "On", tone: "ok" }
        : s.remote.state === "error" ? { text: "Error", tone: "warn" }
        : s.remote.state === "starting" ? { text: "Starting", tone: "neutral" } : { text: "Off", tone: "neutral" };
    case "update": {
      // This computer's operator (the relay itself when relaying); the lab PC only as an indicator.
      const hv = { version: s.health?.version ?? null, build: s.health?.build ?? null, platform: null };
      const h = localOperator(hv, s.relay ?? null);
      const lab = labPc(hv, s.relay ?? null);
      const target = newestVersion(s.siteVersion, s.latest);
      const labNote = lab && operatorBehind(lab.version, target) ? ` · lab PC ${lab.version} needs updating` : "";
      if (!h.version) return describe(key);
      if (target !== s.siteVersion && operatorBehind(h.version, target)) return { text: `${h.version} · GitHub has ${target}${labNote}`, tone: "warn" };
      const same = h.version === s.siteVersion && (!h.build || !s.siteBuild || h.build === s.siteBuild);
      if (same) return { text: `${h.version} · up to date${labNote}`, tone: labNote ? "warn" : "ok" };
      return h.version === s.siteVersion
        ? { text: `${h.version} · different build${labNote}`, tone: "warn" }
        : { text: `Operator ${h.version} · console ${s.siteVersion}${labNote}`, tone: "warn" };
    }
    default:
      return describe(key);
  }
}

/** The one thing to do next on Settings, or null when nothing is known to need attention. */
export function settingsNext(s: SettingsSources): { kind: "warn"; text: string } | null {
  // A missing run drive is normal between offloads, so it shows on its row only, not here.
  const v = rowStatus("validate", s), c = rowStatus("calib", s), u = rowStatus("update", s);
  if (c.tone === "warn") return { kind: "warn", text: "No calibration is active. Run a calibration, then validate it." };
  if (v.tone === "warn") return { kind: "warn", text: v.text === "Not validated" ? "The active calibration hasn't been validated yet." : "Calibration misses the 0.05 mm target. Run the plate calibration, then validate." };
  if (u.tone === "warn") return { kind: "warn", text: "The operator and the console are on different builds. See Update & install." };
  return null;
}
