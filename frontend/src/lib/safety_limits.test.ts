import { test } from "node:test";
import assert from "node:assert/strict";
import { limitRows, limitsPatch } from "./safety_limits.ts";

// Shape captured from the Mac operator's GET /api/safety-limits (2026-12-14), trimmed to what's read.
const LIVE = {
  max_speed: { "1": 5.0, "2": 5.0, "3": 200.0, "4": 200.0 },
  max_accel: { "1": 30.0, "2": 30.0, "3": 1000.0, "4": 1000.0 },
  bounds: {
    max_speed: { "1": [0.1, 20.0], "2": [0.1, 20.0], "3": [0.1, 300.0], "4": [0.1, 400.0] },
    max_accel: { "1": [1.0, 100.0], "2": [1.0, 100.0], "3": [1.0, 2000.0], "4": [1.0, 2000.0] },
  },
};

test("one row per axis, gantries first, each with its limit and hard cap", () => {
  const rows = limitRows(LIVE);
  assert.deepEqual(rows.map((r) => r.name), ["recoater", "printhead", "build piston", "feed piston"]);
  assert.deepEqual(rows[0], { axis: 4, name: "recoater", speed: 200, speedCap: 400, accel: 1000, accelCap: 2000 });
});

test("a missing or failed read gives no rows (never invented limits)", () => {
  assert.deepEqual(limitRows(null), []);
  assert.deepEqual(limitRows({}), []);
});

test("the save body carries only changed values, clamped to each cap", () => {
  const rows = limitRows(LIVE);
  assert.deepEqual(limitsPatch(rows, { "4": { speed: 300 } }), { max_speed: { "4": 300 } });
  assert.deepEqual(limitsPatch(rows, { "4": { speed: 999, accel: 1500 } }), { max_speed: { "4": 400 }, max_accel: { "4": 1500 } });
  assert.deepEqual(limitsPatch(rows, { "4": { speed: 200 } }), {}); // unchanged
});
