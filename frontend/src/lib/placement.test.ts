import assert from "node:assert/strict";
import { test } from "node:test";
import { diagram, fmtImageX, meteorMatches, type PlacementStatus } from "./placement.ts";

test("diagram puts the part where it is placed, centred across the scan", () => {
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
