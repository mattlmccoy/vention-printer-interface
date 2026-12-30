import { test } from "node:test";
import assert from "node:assert/strict";
import { healthChips, layerBand } from "./printhead_live.ts";
import type { MeteorHealth, MeteorSafety, MeteorSwaths } from "./api.ts";
import type { NozzleUsage } from "./nozzle_coverage.ts";

const usage = {
  nozzles_per_head: 2000,
  layers: [
    { layer: 1, first_nozzle: 84, last_nozzle: 742, nozzles_used: 659, ink_px: 1 },
    { layer: 2, first_nozzle: 90, last_nozzle: 700, nozzles_used: 611, ink_px: 1 },
    { layer: 3, first_nozzle: null, last_nozzle: null, nozzles_used: 0, ink_px: 0 },
  ],
  missing: [
    { head: 1, nozzle: 300, plane_nozzle: 300, hits_part: true, layers: [[1, 1]], ink_px: 5 },
    { head: 1, nozzle: 95, plane_nozzle: 95, hits_part: true, layers: [[2, 2]], ink_px: 5 },
  ],
} as unknown as NozzleUsage;

test("the nozzle band of the layer printing now, with dead nozzles under it", () => {
  const b = layerBand(usage, 1)!;
  assert.deepEqual([b.first, b.last, b.used], [84, 742, 659]);
  assert.deepEqual(b.dead.map((m) => m.nozzle), [300]);
  assert.deepEqual(layerBand(usage, 2)!.dead.map((m) => m.nozzle), [95]);
  assert.equal(layerBand(usage, 3)!.used, 0);
  assert.equal(layerBand(usage, 9), null);
  assert.equal(layerBand(null, 1), null);
});

const now = 10_000;
const health = {
  reachable: true, error: null, discovered: true, temp_period_s: 5,
  heads: [{ key: "1:1:1", pcc: 1, hdc: 1, head: 1, temp_c: 38.6, serial: null, supported: false }],
  history: [{ t: now - 5, temps: { "1:1:1": 38.6 } }],
  events: [
    { t: now - 60, kind: "error", text: "boom", action: "logged", paused: false, extra: {} },
    { t: now - 4000, kind: "error", text: "old", action: "logged", paused: false, extra: {} },
  ],
  rules: { pause_on_error: false, temp_limit_c: 45 },
  watchdog: { enabled: true, timeout_s: 20, renew_every_s: 5, armed: true, last_renewal: now - 2, last_error: null, renewals: 3 },
  now,
} as unknown as MeteorHealth;
const safety: MeteorSafety = { estop_stops_head: true, muted: [{ pcc: 1, hdc: 1, whole_board: false, parts: [{ head: 1, part: "rows34" }] }], last_estop: null };
const swaths = { encoder: { frequency_hz: 8940, pd_count: 3, scan_x_px: 11520 } } as unknown as MeteorSwaths;

test("health chips: temperature, errors in the last 10 min, mute, watchdog, encoder", () => {
  const c = Object.fromEntries(healthChips(health, safety, swaths).map((x) => [x.key, x]));
  assert.equal(c.temp.value, "38.6 °C");
  assert.equal(c.temp.tone, "ok");
  assert.equal(c.errors.value, "1 kind in 10 min");
  assert.equal(c.errors.tone, "err");
  assert.equal(c.mute.value, "head 1 rows 3–4 blank");
  assert.equal(c.mute.tone, "warn");
  assert.equal(c.watchdog.value, "armed · 2 s ago");
  assert.equal(c.encoder.value, "8.94 kHz");
});

test("health chips flag a hot head, a dead watchdog and no Meteor", () => {
  const hot = { ...health, history: [{ t: now, temps: { "1:1:1": 47.2 } }], events: [],
    watchdog: { ...health.watchdog, armed: false, last_error: "PCC gone" }, reachable: false } as MeteorHealth;
  const c = Object.fromEntries(healthChips(hot, null, null).map((x) => [x.key, x]));
  assert.equal(c.temp.tone, "err");
  assert.equal(c.errors.value, "none");
  assert.equal(c.watchdog.tone, "err");
  assert.equal(c.meteor.tone, "err");
  assert.equal(c.mute.value, "—");
  assert.equal(c.encoder.value, "—");
});
