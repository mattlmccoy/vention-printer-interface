import { test } from "node:test";
import assert from "node:assert/strict";
import { parseSettingsFile, planChanges } from "./settings_file.ts";
import { DEFAULT_PLAN } from "./print_settings.ts";

test("a saved settings file (or a run's print_settings.json) parses to a plan", () => {
  const text = JSON.stringify({ ...DEFAULT_PLAN, settle_s: 0.05 });
  const r = parseSettingsFile(text);
  assert.ok(r.ok && r.plan.settle_s === 0.05);
  assert.equal(parseSettingsFile("{not json").ok, false);
  assert.equal(parseSettingsFile(JSON.stringify({ hello: 1 })).ok, false); // not a print-settings file
});

test("the load confirmation lists exactly what changes, nested phases included", () => {
  const loaded = { ...DEFAULT_PLAN, settle_s: 0.05, printing: { ...DEFAULT_PLAN.printing, feed_thickness_mm: 0.5 } };
  assert.deepEqual(planChanges(DEFAULT_PLAN, loaded), [
    `printing.feed_thickness_mm: ${DEFAULT_PLAN.printing.feed_thickness_mm} → 0.5`,
    `settle_s: ${DEFAULT_PLAN.settle_s} → 0.05`,
  ]);
  assert.deepEqual(planChanges(DEFAULT_PLAN, DEFAULT_PLAN), []);
});
