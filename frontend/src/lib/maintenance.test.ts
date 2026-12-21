import { test } from "node:test";
import assert from "node:assert/strict";
import { maintenanceView } from "./maintenance.ts";

// Nozzle maintenance during a print (Matt 2026-12-15).
test("running: offer the button; requested mid-pass: say it's finishing the pass", () => {
  assert.deepEqual(maintenanceView({ state: "running", maintenance: { pending: false, active: false } }), { button: true, done: false, banner: null });
  assert.deepEqual(maintenanceView({ state: "running", maintenance: { pending: true, active: false } }),
    { button: false, done: false, banner: "Nozzle maintenance: finishing this pass, then the head parks…" });
});

test("in maintenance during a print: say where the head is and what Resume does", () => {
  assert.deepEqual(maintenanceView({ state: "paused", maintenance: { pending: false, active: true, position_mm: 250, head_was_mm: 5 } }),
    { button: false, done: false, banner: "Nozzle maintenance: head parked at 250 mm. RESUME primes at the spittoon, returns the head and carries on." });
  assert.deepEqual(maintenanceView({ state: "running" }), { button: true, done: false, banner: null }); // older operator: no field
});

// ...and with no print running (Matt 2026-12-16).
test("no print: offer the button (not when faulted or paused)", () => {
  for (const state of ["idle", "done", "aborted"])
    assert.deepEqual(maintenanceView({ state, maintenance: { pending: false, active: false } }), { button: true, done: false, banner: null });
  assert.equal(maintenanceView({ state: "fault", maintenance: { pending: false, active: false } }).button, false);
  assert.equal(maintenanceView({ state: "paused", maintenance: { pending: false, active: false } }).button, false);
});

test("parked with no print: DONE brings the head back", () => {
  assert.deepEqual(maintenanceView({ state: "idle", maintenance: { pending: false, active: true, idle: true, position_mm: 200, head_was_mm: 5 } }),
    { button: false, done: true, banner: "Nozzle maintenance: head parked at 200 mm, heater off. DONE returns the head to 5 mm." });
  assert.equal(maintenanceView({ state: "done", maintenance: { pending: false, active: true, idle: true, position_mm: 250, head_was_mm: null } }).banner,
    "Nozzle maintenance: head parked at 250 mm, heater off. DONE ends it.");
});

test("print stopped while parked (lab 2026-12-21): nothing to RESUME, so DONE shows", () => {
  for (const state of ["aborted", "fault", "idle", "done"]) {
    const v = maintenanceView({ state, maintenance: { pending: false, active: true, idle: false, position_mm: 250, head_was_mm: 5 } });
    assert.equal(v.done, true, state);
    assert.equal(v.banner, "Nozzle maintenance: head parked at 250 mm, heater off. DONE returns the head to 5 mm.");
  }
});
