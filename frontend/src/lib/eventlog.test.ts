import { test } from "node:test";
import assert from "node:assert/strict";
import { describeEvent } from "./eventlog.ts";

test("home names the axes", () => {
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "home", data: { axes: [4] } }),
    "Homed Recoater Gantry");
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "home", data: { axes: [3, 4] } }),
    "Homed Printhead Gantry, Recoater Gantry");
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "home", data: { axes: "all" } }),
    "Homed all axes");
});

test("move + heater + connect read naturally", () => {
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "heater_on", data: {} }), "Heater on");
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "connected", data: { backend: "machinemotion", ip: "192.168.7.2" } }),
    "Connected to MachineMotion (192.168.7.2)");
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "move", data: { axis: 1, applied_mm: 2.5 } }),
    "Moved Build Piston 2.5 mm");
});

test("unknown labels fall back to the raw summary", () => {
  assert.match(describeEvent({ host_timestamp_ns: 0, label: "custom_thing", data: { a: 1 } }), /custom_thing/);
});

test("a computed move distance carries no floating-point noise", () => {
  assert.equal(describeEvent({ host_timestamp_ns: 0, label: "move", data: { axis: 2, applied_mm: -0.30000000000000004 } }),
    "Moved Feed Piston -0.3 mm");
});

test("a repeated Meteor error reads as one line with its count and last time", () => {
  const ev = (data: Record<string, unknown>) => ({ host_timestamp_ns: 0, label: "meteor_health_error", data });
  const last = new Date(2026, 11, 22, 11, 39, 54).getTime() * 1e6;
  const s = describeEvent(ev({ text: "head fault", action: "logged only", count: 1469854, last_seen_ns: last }));
  assert.match(s, /^Meteor error: head fault · logged only · ×1,469,854, last 11:39:54/);
  assert.equal(describeEvent(ev({ text: "head fault", action: "logged only", count: 1, last_seen_ns: last })),
    "Meteor error: head fault · logged only");
  assert.equal(describeEvent(ev({ text: "head fault", action: "logged only" })),  // runs before 0.81.1
    "Meteor error: head fault · logged only");
});
