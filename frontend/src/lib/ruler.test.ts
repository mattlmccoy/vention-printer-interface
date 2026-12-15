import assert from "node:assert/strict";
import { test } from "node:test";
import { landsText, nearestTick, resolvePick, rulerPrintProblem } from "./ruler.ts";

const D = 99.2;

test("middle only: that tick", () => {
  const r = resolvePick({ middle: 3, left: null, right: null }, D);
  assert.equal(r.value, 3);
  assert.equal(r.source, "middle");
  assert.equal(r.needsChoice, false);
});

test("edges that agree with the middle: the edges' midpoint wins", () => {
  const r = resolvePick({ middle: 3, left: -47, right: 53 }, D);
  assert.equal(r.value, 3);
  assert.equal(r.source, "edges");
  assert.equal(r.width, 100);
  assert.equal(r.widthOk, true);
  const near = resolvePick({ middle: 2, left: -47, right: 54 }, D);
  assert.equal(near.value, 3.5);
  assert.equal(near.needsChoice, false);
});

test("edges 5 mm from the middle, width right: ask, recommend the edges", () => {
  const r = resolvePick({ middle: 3, left: -42, right: 58 }, D);
  assert.equal(r.needsChoice, true);
  assert.equal(r.value, null);
  assert.equal(r.recommend, "edges");
  assert.equal(r.edgeMid, 8);
  assert.equal(r.disagree, 5);
});

test("edges far from the middle and the width is wrong: recommend the middle", () => {
  const r = resolvePick({ middle: 3, left: -40, right: 72 }, D);
  assert.equal(r.needsChoice, true);
  assert.equal(r.recommend, "middle");
  assert.equal(r.width, 112);
  assert.equal(r.widthOk, false);
});

test("one edge alone is ignored; edges alone give their midpoint", () => {
  assert.equal(resolvePick({ middle: 1, left: -48, right: null }, D).value, 1);
  assert.equal(resolvePick({ middle: null, left: -48, right: null }, D).value, null);
  const e = resolvePick({ middle: null, left: -47, right: 53 }, D);
  assert.equal(e.value, 3);
  assert.equal(e.source, "edges");
});

test("the result in plain words", () => {
  assert.equal(landsText(3, true), "Jobs land 3 mm left of center");
  assert.match(landsText(-2.5, true), /2\.5 mm right of center/);
  assert.equal(landsText(0, true), "Jobs land in the center");
  assert.doesNotMatch(landsText(3, false), /left|right/);
});

test("taps snap to the nearest 1 mm tick, inside the ruler", () => {
  assert.equal(nearestTick(2.4), 2);
  assert.equal(nearestTick(-2.6), -3);
  assert.equal(nearestTick(80.6), 80);
  assert.equal(nearestTick(-95), -80);
});

// Lab 2026-12-15: the ruler's print faulted at the spit (head never moved) and step 2 still said
// "read the ruler" — a failed print must say so instead.
test("a ruler print that faulted or was aborted is reported, with the reason", () => {
  assert.equal(rulerPrintProblem("fault", "printhead at 3.10 mm, spittoon at 0.00 +/- 2.0 mm -- refusing to spit onto the bed"),
    "The ruler didn't print: printhead at 3.10 mm, spittoon at 0.00 +/- 2.0 mm -- refusing to spit onto the bed");
  assert.equal(rulerPrintProblem("aborted", ""), "The ruler didn't print: the print was stopped");
  assert.equal(rulerPrintProblem("done", ""), null);
  assert.equal(rulerPrintProblem("running", ""), null);
});
