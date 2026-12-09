import { test } from "node:test";
import assert from "node:assert/strict";
import { pct, printCheckUrl, streakText, verdictLabel } from "./print_check.ts";

test("verdict labels", () => {
  assert.equal(verdictLabel("good"), "printed as planned");
  assert.equal(verdictLabel("check"), "check this layer");
  assert.equal(verdictLabel("bad"), "under-printed");
  assert.equal(verdictLabel(undefined, "no_calibration"), "no bed calibration");
  assert.equal(verdictLabel(undefined, "no_capture"), "no photo");
  assert.equal(verdictLabel(undefined, "empty_layer"), "nothing to print");
  assert.equal(verdictLabel(undefined, "not_visible"), "no binder visible");
});

test("percent formatting", () => {
  assert.equal(pct(0.9634), "96%");
  assert.equal(pct(null), "—");
  assert.equal(pct(undefined), "—");
});

test("streaks say where across the scan, and which job pixel rows", () => {
  assert.equal(streakText({ y_mm: 10, width_mm: 0.6, coverage: 0.05, job_px: [283, 300] }),
    "10.0 mm across the scan, 0.6 mm wide (image rows 283–300), 5% printed");
});

test("overlay url", () => {
  assert.equal(printCheckUrl("http://x", "run 1", 5, "part/a"),
    "http://x/api/analysis/run%201/print-check.png?layer=5&folder=part%2Fa");
});
