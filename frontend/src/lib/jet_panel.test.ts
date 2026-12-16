import { test } from "node:test";
import assert from "node:assert/strict";
import { jetPanelState, placePanel } from "./jet_panel.ts";

// Jet & clean window (lab 2026-12-15): jet + clean anywhere, no confirm, not mid-print.
const idle = { printState: null, meteorReachable: true, positionKnown: true, cleaning: false };

test("idle with Meteor + a known head position: both buttons live, no print confirm", () => {
  assert.deepEqual(jetPanelState(idle), { why: null, jetOk: true, cleanOk: true, duringPrint: false });
});

test("paused print is allowed (sent as confirmed); a running print blocks both", () => {
  assert.deepEqual(jetPanelState({ ...idle, printState: "paused" }), { why: null, jetOk: true, cleanOk: true, duringPrint: true });
  const r = jetPanelState({ ...idle, printState: "running" });
  assert.equal(r.jetOk || r.cleanOk, false);
  assert.match(r.why!, /pause/i);
});

test("says why when it can't fire: Meteor down, position unknown, a clean running", () => {
  assert.match(jetPanelState({ ...idle, meteorReachable: false }).why!, /Meteor/);
  assert.match(jetPanelState({ ...idle, positionKnown: false }).why!, /controller/);
  const c = jetPanelState({ ...idle, cleaning: true });
  assert.equal(c.jetOk, false);
  assert.equal(c.cleanOk, false);
});

test("dragging near the right edge snaps to it; the panel always stays on screen", () => {
  assert.deepEqual(placePanel({ x: 1000, y: 100 }, { w: 280, h: 400 }, { w: 1300, h: 800 }), { x: 1008, y: 100, snapped: true });
  assert.deepEqual(placePanel({ x: 300, y: 200 }, { w: 280, h: 400 }, { w: 1300, h: 800 }), { x: 300, y: 200, snapped: false });
  assert.deepEqual(placePanel({ x: -50, y: 900 }, { w: 280, h: 400 }, { w: 1300, h: 800 }), { x: 0, y: 400, snapped: false });
});

test("the window remembers floating vs docked in the sidebar (default floating)", async () => {
  const { loadJetMode, saveJetMode } = await import("./jet_panel.ts");
  const m = new Map<string, string>();
  const store = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
  assert.equal(loadJetMode(store), "float");
  saveJetMode(store, "dock");
  assert.equal(loadJetMode(store), "dock");
  m.set("vpi.jetPanel.mode", "junk");
  assert.equal(loadJetMode(store), "float");
});

test("the extras (maintenance, auto-spit) start collapsed and remember being opened", async () => {
  const { loadMoreOpen, saveMoreOpen } = await import("./jet_panel.ts");
  const m = new Map<string, string>();
  const store = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); } };
  assert.equal(loadMoreOpen(store), false);
  saveMoreOpen(store, true);
  assert.equal(loadMoreOpen(store), true);
  saveMoreOpen(store, false);
  assert.equal(loadMoreOpen(store), false);
  assert.equal(loadMoreOpen(null), false);
});
