import { test } from "node:test";
import assert from "node:assert/strict";
import { armHint, singleStepConfirm, cycleIndex, fmtAccel, fmtMm, fmtSecs, fmtSpeed, gantryJogButtons, gantryJogLabels, gates, heightMismatch, tri } from "./format.ts";
import type { StatusPayload } from "./telemetry.ts";

function status(state: StatusPayload["controller"]["state"], armed: boolean, print_settings = "idle"): StatusPayload {
  return {
    device: {},
    events: [],
    job: null,
    controller: { state, backend: "simulated", armed, fault_reasons: [], warnings: [], read_error: null,
      limits: { max_speed: {}, max_accel: {}, travel_min: {}, travel_max: {}, heater_max_on_s: 120, telemetry_timeout_s: 2, near_limit_mm: 5 },
      heater: { on: null, commanded_on: false, on_s: 0, max_on_s: 120 }, telemetry: null },
    axis_motion: {},
    print: { state: print_settings as StatusPayload["print"]["state"], macro: null, part_zero_mm: null, part_height_measured_mm: null, step_index: 0, n_steps: 0, phase: "", layer: 0, n_layers: 0, part_height_mm: 0, elapsed_s: 0, single_step: false, reason: "", current_step: null, plan: null },
    auto_log: true,
    recording: { active: false, run: null },
  };
}

test("gates mirror the T&C rules", () => {
  assert.equal(gates(null, false).connected, false);
  const g = gates(status("connected", false), true);
  assert.deepEqual([g.connected, g.armed, g.controllable, g.faulted], [true, false, false, false]);
  const a = gates(status("connected", true), true);
  assert.equal(a.controllable, true);
  const f = gates(status("fault", true), true);
  assert.deepEqual([f.connected, f.controllable, f.faulted], [true, true, true]);
  assert.equal(gates(status("connected", true), false).controllable, false);
  assert.equal(gates(status("connected", true, "paused"), true).printActive, true);
});

test("formatters", () => {
  assert.equal(fmtMm(12.345), "12.35 mm");
  assert.equal(fmtMm(null), "—");
  assert.equal(fmtSpeed(2.5), "2.5 mm/s");
  assert.equal(fmtSpeed(100), "100 mm/s");
  assert.equal(fmtSecs(75), "1:15");
  assert.equal(fmtSecs(9), "9s");
  assert.equal(tri(null, "ON", "off"), "?");
  assert.equal(tri(true, "ON", "off"), "ON");
});

test("accel formatter and home-side gantry jog labels", () => {
  assert.equal(fmtAccel(500), "500 mm/s²");
  assert.equal(fmtAccel(15), "15 mm/s²");
  assert.equal(fmtAccel(null), "—");
  // printhead homes LEFT: toward-home arrow points left, away points right
  // Jog buttons name the STEP, never "home": "◀ home" read as the Home button (2026-12-10), so the
  // only button that says Home is the real one (⌂ Home). Arrows still point at the real home side.
  assert.deepEqual(gantryJogLabels("left", 10), { toHome: "◀ 10 mm", away: "10 mm ▶" });
  // recoater homes RIGHT: toward-home arrow points right, away points left
  assert.deepEqual(gantryJogLabels("right", 0.1), { toHome: "0.1 mm ▶", away: "◀ 0.1 mm" });
  for (const side of ["left", "right"] as const) {
    const l = gantryJogLabels(side, 5);
    assert.ok(!/home/i.test(l.toHome + l.away), "a jog label must not say home");
  }
});

test("arm hint is state-specific", () => {
  assert.match(armHint(gates(null, false), []), /unreachable/);
  assert.match(armHint(gates(status("connected", false), true), []), /ARM/);
  assert.match(armHint(gates(status("fault", false), true), ["x"]), /FAULT: x/);
});


test("height mismatch and cycle index", () => {
  assert.equal(heightMismatch(null, 2, 2), false);
  assert.equal(heightMismatch(2.4, 2, 2), false);
  // A running print's compiled height leads the physical drop by up to one full layer (the height
  // increments at layer_start, before the piston drops), so measured trailing by ~one layer is
  // NORMAL and must NOT warn — this was the spurious "part height differs" trigger.
  assert.equal(heightMismatch(0, 2, 2), false);   // trailing exactly one 2 mm layer (in-flight drop)
  assert.equal(heightMismatch(2.9, 2, 2), false); // ~one layer off incl. settling noise
  assert.equal(heightMismatch(0, 0.2, 0.2), false); // one precoat layer behind
  // A genuinely missed/stalled drop leaves the piston ~two layers behind at the next boundary → warn.
  assert.equal(heightMismatch(0, 4, 2), true);    // two 2 mm layers behind (missed drop)
  assert.equal(heightMismatch(5.2, 2, 2), true);  // > 1.5 layers off
  const plan = { recoater_end_mm: 950, heater_end_mm: 600, printhead_end_mm: 900 };
  assert.equal(cycleIndex({ kind: "move_rel", axis: 1, value: 2, phase: "printing" }, plan), 1);
  assert.equal(cycleIndex({ kind: "move_abs", axis: 4, value: 950, phase: "printing" }, plan), 2);
  assert.equal(cycleIndex({ kind: "move_rel", axis: 2, value: -2, phase: "printing" }, plan), 3);
  assert.equal(cycleIndex({ kind: "move_abs", axis: 4, value: 5, phase: "printing" }, plan), 4);
  assert.equal(cycleIndex({ kind: "move_abs", axis: 3, value: 900, phase: "printing" }, plan), 5);
  assert.equal(cycleIndex({ kind: "move_abs", axis: 4, value: 600, phase: "printing" }, plan), 6);
  assert.equal(cycleIndex({ kind: "home", axis: null, value: null, phase: "setup" }, plan), 0);
});

// ---- float-noise-free display (the "55.99999999999999 mm" sig-fig bug) -----------------------
import { cleanNum, fmtMmAuto } from "./format.ts";

test("cleanNum strips floating-point noise and trailing zeros", () => {
  assert.equal(cleanNum(55.99999999999999), "56");
  assert.equal(cleanNum(0.19999999999999996), "0.2");
  assert.equal(cleanNum(10.600000000000001), "10.6");
  assert.equal(cleanNum(457.3744967412675), "457.37");
  assert.equal(cleanNum(0.05), "0.05");
  assert.equal(cleanNum(-0.0000001), "0"); // never "-0"
  assert.equal(cleanNum(145), "145");
  assert.equal(cleanNum(1.23456, 3), "1.235");
});

test("fmtMmAuto adds the unit and shows unknown as a dash", () => {
  assert.equal(fmtMmAuto(55.99999999999999), "56 mm");
  assert.equal(fmtMmAuto(null), "—");
  assert.equal(fmtMmAuto(undefined), "—");
  assert.equal(fmtMmAuto(Number.NaN), "—");
});

// Control lays the two jog buttons out as on screen: ◀ on the left, ▶ on the right, for BOTH gantries
// (2026-12-10: the recoater's were mirrored because toHome always rendered first). Wiring follows home side:
// sign -1 = toward 0 = toward home. Printhead homes LEFT, recoater homes RIGHT.
test("gantry jog buttons are ◀ then ▶ and wired to the home side", () => {
  assert.deepEqual(gantryJogButtons("left", 10), [
    { label: "◀ 10 mm", sign: -1, toHome: true },
    { label: "10 mm ▶", sign: 1, toHome: false },
  ]);
  assert.deepEqual(gantryJogButtons("right", 10), [
    { label: "◀ 10 mm", sign: 1, toHome: false },
    { label: "10 mm ▶", sign: -1, toHome: true },
  ]);
});

test("turning single-step ON during a running print asks first; off, or not running, does not", () => {
  assert.match(singleStepConfirm(true, "running") ?? "", /pause after every step/);
  assert.equal(singleStepConfirm(false, "running"), null); // turning it off resumes: no ask
  assert.equal(singleStepConfirm(true, "paused"), null); // already stopped: stepping is the point
  assert.equal(singleStepConfirm(true, undefined), null);
});
