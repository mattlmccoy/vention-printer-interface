import assert from "node:assert/strict";
import { test } from "node:test";
import { agreementLevel, fmtDuration, fmtMs, fmtPpm, linePath, scaleSentence, statusText, yDomain, type EncoderSummary } from "./encoder.ts";

const summary = (over: Partial<EncoderSummary> = {}): EncoderSummary => ({
  mm_per_px: -0.03528, scale_ppm: 0, scale_fitted: true, direction: "inverted", offsets_mm: { "0": 12.5 },
  lag_ms: 40, lag_fitted: true, backlash_fitted: true, rms_mm: 0.05, p95_mm: 0.1, max_mm: 0.2, pairs: 300,
  trimmed: 0, span_mm: 800, error_over_span_mm: 0, backlash_mm: 0.1, ...over,
});

test("ppm and lag formatting", () => {
  assert.equal(fmtPpm(812.4), "+812 ppm");
  assert.equal(fmtPpm(-30), "-30 ppm");
  assert.equal(fmtPpm(25000), "+2.50 %");
  assert.equal(fmtPpm(null), "—");
  assert.equal(fmtMs(-12.4), "-12 ms");
  assert.equal(fmtMs(40), "+40 ms");
});

test("scale sentence says which way and how much over the travel", () => {
  assert.match(scaleSentence(summary({ scale_ppm: 800, error_over_span_mm: 0.64 })), /\+800 ppm more gantry travel.*0\.64 mm over the 800 mm/);
  assert.match(scaleSentence(summary({ scale_ppm: -400, error_over_span_mm: -0.32 })), /less gantry travel.*0\.32 mm/);
  assert.match(scaleSentence(summary({ scale_ppm: 10, error_over_span_mm: 0.008 })), /agree on distance/);
  assert.match(scaleSentence(summary({ scale_fitted: false })), /needs 50 mm/);
});

test("agreement levels", () => {
  assert.equal(agreementLevel(0.05), "ok");
  assert.equal(agreementLevel(0.2), "warn");
  assert.equal(agreementLevel(1), "err");
});

test("every status but ok explains itself", () => {
  assert.equal(statusText("ok"), "");
  for (const s of ["no_encoder", "no_gantry", "no_overlap", "no_motion"] as const) assert.ok(statusText(s).length > 10);
});

test("line path breaks at gaps and maps into the box", () => {
  const d = linePath([{ x: 0, y: 0 }, { x: 1, y: 1 }, { x: 2, y: NaN }, { x: 3, y: 0 }],
    { x0: 0, x1: 30, y0: 0, y1: 10 }, { xMin: 0, xMax: 3, yMin: 0, yMax: 1 });
  assert.equal(d, "M0.0,10.0L10.0,0.0M30.0,10.0");
});

test("y domain includes zero, pads, and never collapses", () => {
  assert.deepEqual(yDomain([5, 10]), { yMin: -1, yMax: 11 });
  const flat = yDomain([0, 0]);
  assert.ok(flat.yMax > flat.yMin);
  const tight = yDomain([0.01, 0.02], false, 0.1);
  assert.ok(tight.yMax - tight.yMin >= 0.2);
});

test("durations", () => {
  assert.equal(fmtDuration(45.4), "45 s");
  assert.equal(fmtDuration(150), "2 min 30 s");
  assert.equal(fmtDuration(120), "2 min");
  assert.equal(fmtDuration(null), "—");
});
