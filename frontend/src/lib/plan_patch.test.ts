import { test } from "node:test";
import assert from "node:assert/strict";
import { planDiff, rebasePlan } from "./plan_patch.ts";

const base = { spit_count: 500, purge_dwell_s: 2, printing: { n_layers: 10, feed_thickness_mm: 0.5 }, thin_precoat: { n_layers: 6 } };

test("planDiff keeps only what the operator changed, per phase field", () => {
  const edited = { ...base, spit_count: 1500, printing: { ...base.printing, feed_thickness_mm: 0.6 } };
  assert.deepEqual(planDiff(base, edited), { spit_count: 1500, printing: { feed_thickness_mm: 0.6 } });
  assert.deepEqual(planDiff(base, base), {});
});

test("a reload keeps unsaved edits on top of the operator's newer plan (connection blip)", () => {
  const edited = { ...base, spit_count: 1500 };
  const server = { ...base, thin_precoat: { n_layers: 8 } }; // saved elsewhere meanwhile
  assert.deepEqual(rebasePlan(server, base, edited), { ...server, spit_count: 1500 });
});

test("a field the operator changed since loading wins over the edit (job's layer count)", () => {
  const edited = { ...base, spit_count: 1500, printing: { ...base.printing, n_layers: 12 } };
  const server = { ...base, printing: { ...base.printing, n_layers: 40 } }; // a job was selected
  assert.deepEqual(rebasePlan(server, base, edited), { ...server, spit_count: 1500 });
});

test("saving a diff can't revert a field saved elsewhere", () => {
  const stale = { ...base };                     // this form loaded before Routine saved thin precoats
  const edited = { ...stale, spit_count: 1500 };
  const patch = planDiff(stale, edited);
  assert.equal("thin_precoat" in patch, false);  // so the server's newer thin_precoat survives
});
