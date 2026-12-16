import { test } from "node:test";
import assert from "node:assert/strict";
import { maintenanceView } from "./maintenance.ts";

// Nozzle maintenance during a print (Matt 2026-12-15).
test("running: offer the button; requested mid-pass: say it's finishing the pass", () => {
  assert.deepEqual(maintenanceView({ state: "running", maintenance: { pending: false, active: false } }), { button: true, banner: null });
  assert.deepEqual(maintenanceView({ state: "running", maintenance: { pending: true, active: false } }),
    { button: false, banner: "Nozzle maintenance: finishing this pass, then the head parks…" });
});

test("in maintenance: say where the head is and what Resume does; nothing when idle", () => {
  assert.deepEqual(maintenanceView({ state: "paused", maintenance: { pending: false, active: true, position_mm: 250, head_was_mm: 5 } }),
    { button: false, banner: "Nozzle maintenance: head parked at 250 mm. RESUME primes at the spittoon, returns the head and carries on." });
  assert.deepEqual(maintenanceView({ state: "idle", maintenance: { pending: false, active: false } }), { button: false, banner: null });
  assert.deepEqual(maintenanceView({ state: "running" }), { button: true, banner: null }); // older operator: no field
});
