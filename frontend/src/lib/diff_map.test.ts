import { test } from "node:test";
import assert from "node:assert/strict";
import { diffUrl, scoreBars, stepLayer } from "./diff_map.ts";

const rows = [
  { layer: 3, cad_layer: 1, ref_layer: 3, mean: 0, p1: -1, p99: 1, p99_abs: 2, changed_frac: 0.1 },
  { layer: 4, cad_layer: 2, ref_layer: 4, mean: 0, p1: -9, p99: 1, p99_abs: 9, changed_frac: 0.5 },
  { layer: 6, cad_layer: 4, ref_layer: 6, mean: 0, p1: -1, p99: 1, p99_abs: 2, changed_frac: 0.0 },
];

test("diff map url: stage vs stage, or vs the previous layer", () => {
  assert.equal(diffUrl("http://x", "run 1", { layer: 4, stage: "post_heat", refStage: "post_jet", gain: 4 }),
    "http://x/api/analysis/run%201/diff.png?layer=4&stage=post_heat&gain=4&ref_stage=post_jet");
  assert.equal(diffUrl("", "r", { layer: 5, stage: "post_jet", refStage: null, gain: 8 }),
    "/api/analysis/r/diff.png?layer=5&stage=post_jet&gain=8");
});

test("score bars scale to the busiest layer", () => {
  const bars = scoreBars(rows, 40);
  assert.deepEqual(bars.map((b) => b.layer), [3, 4, 6]);
  assert.equal(bars[1].h, 40);
  assert.equal(bars[0].h, 8);
  assert.equal(bars[2].h, 1); // never invisible
});

test("step through the layers that have a score", () => {
  assert.equal(stepLayer(rows, 3, +1), 4);
  assert.equal(stepLayer(rows, 4, +1), 6);
  assert.equal(stepLayer(rows, 6, +1), 6);
  assert.equal(stepLayer(rows, 3, -1), 3);
  assert.equal(stepLayer(rows, 5, -1), 4);
  assert.equal(stepLayer([], 5, +1), 5);
});
