import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { rowStatus, settingsNext, type SettingsSources } from "./settings_status.ts";
import { SETTINGS_ITEMS } from "./settings_groups.ts";

// Captured from the lab Mac's operator on 2026-12-09 (see the fixture's "captured" field).
const fx = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "settings_sources_20261209.json"), "utf8"));
const real: SettingsSources = { plan: fx.plan, remote: fx.remote, calibrations: fx.calibrations, drives: fx.drives, health: fx.health, siteVersion: "0.27.0", siteBuild: "d1d69ca" };
const none: SettingsSources = { siteVersion: "0.27.0", siteBuild: "d1d69ca" };

test("pistons shows both maxes", () => assert.deepEqual(rowStatus("pistons", real), { text: "Feed 84.0 · build 77.6 mm", tone: "neutral" }));
test("calibrate names the active calibration", () => assert.deepEqual(rowStatus("calib", real), { text: "Active since 27 Oct", tone: "ok" }));
test("validate warns when the active calibration failed", () => assert.deepEqual(rowStatus("validate", real), { text: "0.075 mm worst · target 0.05", tone: "warn" }));
test("history counts saved calibrations", () => assert.deepEqual(rowStatus("history", real), { text: "2 saved", tone: "neutral" }));
test("offload warns with no run drive", () => assert.deepEqual(rowStatus("offload", real), { text: "No run drive connected", tone: "warn" }));
test("remote access off", () => assert.deepEqual(rowStatus("remote", real), { text: "Off", tone: "neutral" }));
test("update is up to date when version and commit match", () => assert.deepEqual(rowStatus("update", real), { text: "0.27.0 · up to date", tone: "ok" }));
test("update warns when the commits differ even if the version matches", () => {
  assert.deepEqual(rowStatus("update", { ...real, siteBuild: "aaf07ab" }), { text: "0.27.0 · different build", tone: "warn" });
});
test("update names both versions when they differ", () => {
  assert.deepEqual(rowStatus("update", { ...real, siteVersion: "0.28.0" }), { text: "Operator 0.27.0 · console 0.28.0", tone: "warn" });
});
test("validate with no validation yet", () => {
  const cals = fx.calibrations.map((c: { active: boolean }) => (c.active ? { ...c, validation: { count: 0, status: "none", latest: null } } : c));
  assert.deepEqual(rowStatus("validate", { ...real, calibrations: cals }), { text: "Not validated", tone: "warn" });
});
test("no active calibration", () => {
  const cals = fx.calibrations.map((c: object) => ({ ...c, active: false }));
  assert.deepEqual(rowStatus("calib", { ...real, calibrations: cals }), { text: "No active calibration", tone: "warn" });
});
test("unknown never looks healthy: with nothing loaded every row is its plain description", () => {
  for (const item of SETTINGS_ITEMS) assert.deepEqual(rowStatus(item.key, none), { text: item.sub, tone: "neutral" }, item.key);
});
test("next step points at the failed validation first", () => {
  assert.deepEqual(settingsNext(real), { kind: "warn", text: "Calibration misses the 0.05 mm target. Run the plate calibration, then validate." });
});
test("next step with nothing loaded claims nothing", () => assert.equal(settingsNext(none), null));

test("through a relay the update row is this computer's, with a lab PC indicator", () => {
  const relay = { relay: true as const, version: "0.35.3", build: "abc1234" };
  const lab = { version: "0.34.0", build: "1e0e642" };
  assert.deepEqual(rowStatus("update", { siteVersion: "0.35.3", siteBuild: "abc1234", health: lab, relay }),
    { text: "0.35.3 · up to date · lab PC 0.34.0 needs updating", tone: "warn" });
  assert.deepEqual(rowStatus("update", { siteVersion: "0.35.3", siteBuild: "abc1234", health: { version: "0.35.3", build: "abc1234" }, relay }),
    { text: "0.35.3 · up to date", tone: "ok" });
});

test("update is NOT up to date when GitHub has a newer release than this console and operator", () => {
  // The lab PC serving its own 0.37.0 page: console == operator, but GitHub is on 0.38.3.
  assert.deepEqual(rowStatus("update", { siteVersion: "0.37.0", siteBuild: "1a4f178", health: { version: "0.37.0", build: "1a4f178" }, latest: "0.38.3" }),
    { text: "0.37.0 · GitHub has 0.38.3", tone: "warn" });
  assert.deepEqual(rowStatus("update", { siteVersion: "0.38.3", siteBuild: "0892471", health: { version: "0.38.3", build: "0892471" }, latest: "0.38.3" }),
    { text: "0.38.3 · up to date", tone: "ok" });
});


// Placement in the cylinder (2026-12-10). Shape follows lib/placement.ts PlacementStatus; values are
// today's real lab events (PD-to-edge 355 mm typed in, the edge jogged to at 720 mm on the gantry).
// No live PlacementStatus could be captured (relay + lab PC link down), so this is shape-only.
test("placement row: calibrated distance, the software-PD edge, or not calibrated", () => {
  const geo = { pd_to_edge_mm: 355, cylinder_diameter_mm: 99.2, pd_gantry_mm: null, edge_gantry_mm: 720, pd_gantry_source: null, source: "typed in", saved_at: 1 };
  assert.deepEqual(rowStatus("placement", { ...real, placement: { geometry: geo, trigger: { mode: "sensor" } } }), { text: "Calibrated · 355 mm", tone: "ok" });
  assert.deepEqual(rowStatus("placement", { ...real, placement: { geometry: geo, trigger: { mode: "software", park_mm: 250 } } }), { text: "Calibrated · edge at 720 mm", tone: "ok" });
  assert.deepEqual(rowStatus("placement", { ...real, placement: { geometry: { ...geo, pd_to_edge_mm: null }, trigger: { mode: "sensor" } } }), { text: "Not calibrated", tone: "warn" });
});

test("the speed-limits row shows the gantry limits", () => {
  const st = rowStatus("limits", { siteVersion: "0", siteBuild: "", limits: { max_speed: { "3": 200, "4": 300 } } });
  assert.equal(st.text, "Recoater 300 · printhead 200 mm/s");
  assert.equal(rowStatus("limits", { siteVersion: "0", siteBuild: "" }).text, "Max speed and acceleration per axis");
});

test("the shared-settings row summarises sync state", () => {
  const shared = { enabled: false, folder: null, machine: "x", items: {} };
  assert.match(rowStatus("shared", { siteVersion: "0", siteBuild: "", shared }).text, /Not shared/);
  assert.equal(rowStatus("shared", { siteVersion: "0", siteBuild: "" }).text, "Same settings on every computer");
});
