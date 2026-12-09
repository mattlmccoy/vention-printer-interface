import { test } from "node:test";
import assert from "node:assert/strict";
import { cleanMissingInput, headBins, missingText, usedShare } from "./nozzle_coverage.ts";

test("head bins: the busiest layer count per bin, 0..1", () => {
  const per = Array(20).fill(0);
  per[3] = 4; per[4] = 2; per[15] = 1;
  const bins = headBins(per, 20, 5);
  assert.deepEqual(bins, [1, 0.5, 0, 0.25, 0]); // 4 nozzles per bin: indexes 3 | 4 | . | 15 | .
});

test("share of the head used", () => {
  assert.equal(usedShare([84, 742], 2000), "659 nozzles (33% of the head)");
  assert.equal(usedShare(null, 2000), "no ink in this job");
});

test("what-if input is cleaned to head:nozzle pairs", () => {
  assert.equal(cleanMissingInput(" 1:300, 1:1500 ,junk, 2:x, 1:0 "), "1:300,1:1500");
  assert.equal(cleanMissingInput("300"), "1:300"); // bare numbers mean head 1
  assert.equal(cleanMissingInput(""), "");
});

test("missing nozzle text", () => {
  assert.equal(missingText({ head: 1, nozzle: 300, plane_nozzle: 300, hits_part: true, layers: [[1, 121], [130, 131]], ink_px: 5000 }),
    "head 1 nozzle 300 hits the part on layers 1–121, 130–131");
  assert.equal(missingText({ head: 1, nozzle: 1500, plane_nozzle: 1500, hits_part: false, layers: [], ink_px: 0 }),
    "head 1 nozzle 1500 is outside the part on every layer");
});
