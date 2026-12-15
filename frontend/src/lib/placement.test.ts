import assert from "node:assert/strict";
import { test } from "node:test";
import { diagram, fmtImageX, meteorMatches, placementLine, type PlacementStatus } from "./placement.ts";

test("diagram puts the part where it is placed, centered across the scan", () => {
  const d = diagram(100, 30, 20, 35, 228);
  const s = (228 - 28) / 100;
  assert.equal(d.circle.r, 50 * s);
  assert.equal(d.part.x, 14 + 35 * s);
  assert.equal(d.part.w, 30 * s);
  assert.equal(d.part.y + d.part.h / 2, d.circle.cy);
  assert.equal(d.edgeX, 14);
});

test("Image X formatting and whether Meteor already has it", () => {
  assert.equal(fmtImageX(349.6), "349.60 mm");
  assert.equal(fmtImageX(null), "—");
  const st = (want: number | undefined, have: number | undefined) => ({
    plan: { image_x: want == null ? undefined : { true_mm: want, meteor_mm: want, scale_ppm: 0 } },
    meteor: { x_mm: have },
  }) as unknown as PlacementStatus;
  assert.equal(meteorMatches(st(349.604, 349.6)), true);
  assert.equal(meteorMatches(st(349.6, 355)), false);
  assert.equal(meteorMatches(st(undefined, 355)), null);
});


// The one-line Print summary (2026-12-10: the calibration moved to Settings). Shape-only fixture.
test("placementLine: one line for Print — placed, calibrated or not, Meteor in step or not", () => {
  const base: PlacementStatus = {
    geometry: { pd_to_edge_mm: 355, cylinder_diameter_mm: 99.2, pd_gantry_mm: null, edge_gantry_mm: 720, pd_gantry_source: null, source: "typed in", saved_at: 1 },
    history: [], auto: true, trigger: { mode: "sensor" }, scale_ppm: 0,
    plan: { job: "J", cylinder_diameter_mm: 99.2, bbox_x_mm: 60.3, bbox_y_mm: 60, scale_ppm: 0, problems: [], part_x_mm: 19.47, centred: true,
      image_x: { true_mm: 374.47, meteor_mm: 374.47, scale_ppm: 0 } },
    meteor: { x_mm: 374.47 },
  };
  // VPI never writes Meteor's Image X (2026-12-15): say where the part LANDS at Meteor's value
  assert.deepEqual(placementLine(base), { text: "centered · lands 19.5 mm in, as planned", tone: "ok" });
  assert.deepEqual(placementLine({ ...base, meteor: { x_mm: 355 } }),
    { text: "centered · lands 0.0 mm in, 19.5 mm early — Image X 374.47 mm in MetIndustrial would put it there", tone: "warn" });
  assert.deepEqual(placementLine({ ...base, meteor: { x_mm: 380 } }),
    { text: "centered · lands 25.0 mm in, 5.5 mm late — Image X 374.47 mm in MetIndustrial would put it there", tone: "warn" });
  assert.deepEqual(placementLine({ ...base, geometry: { ...base.geometry, pd_to_edge_mm: null } }),
    { text: "not calibrated — Settings › Calibration › Placement", tone: "warn" });
  assert.deepEqual(placementLine({ ...base, plan: { ...base.plan, fit_problems: ["the part ends 3.0 mm past the cylinder's far edge"] } }),
    { text: "the part ends 3.0 mm past the cylinder's far edge", tone: "bad" });
});
