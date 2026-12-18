import { test } from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_QUICK, loadQuickDefaults, quickActionState, quickButtonDisabled, quickExtras, saveQuickDefaults } from "./quick_actions.ts";

// Quick actions (2026-12-10 mockup): one strip of spit / clean / park / home on Print, Priming,
// Control and Meteor. The counts come from defaults the Meteor › Nozzles card remembers.
const mem = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); } }; };

test("quick defaults start sensible, save, reload, and are clamped", () => {
  const s = mem();
  assert.deepEqual(loadQuickDefaults(s), DEFAULT_QUICK);
  saveQuickDefaults(s, { spitCount: 500 });
  assert.equal(loadQuickDefaults(s).spitCount, 500);
  assert.equal(loadQuickDefaults(s).cleanS, DEFAULT_QUICK.cleanS);
  saveQuickDefaults(s, { spitCount: 0, cleanS: 999, cleanHz: 10 });
  assert.deepEqual(loadQuickDefaults(s), { spitCount: 1, cleanS: 120, cleanHz: 82 });
  assert.deepEqual(loadQuickDefaults({ getItem: () => "not json", setItem: () => undefined }), DEFAULT_QUICK);
  assert.deepEqual(loadQuickDefaults(null), DEFAULT_QUICK);
});

test("quickActionState: locked during a print; spit/clean need Meteor; park/home need control", () => {
  const ready = quickActionState({ controllable: true, printActive: false, meteorReachable: true, spittoonMm: 0 });
  assert.deepEqual(ready, { spit: null, clean: null, park: null, home: null });
  const printing = quickActionState({ controllable: true, printActive: true, meteorReachable: true, spittoonMm: 0 });
  assert.equal(printing.spit, "locked during a print");
  assert.equal(printing.home, "locked during a print");
  const noMeteor = quickActionState({ controllable: true, printActive: false, meteorReachable: false, spittoonMm: 0 });
  assert.equal(noMeteor.spit, "Meteor not connected");
  assert.equal(noMeteor.park, null);
  const readOnly = quickActionState({ controllable: false, printActive: false, meteorReachable: true, spittoonMm: 0 });
  assert.equal(readOnly.park, "take control (ARM) first");
  assert.equal(readOnly.spit, "take control (ARM) first");  // spit parks the head first
  assert.equal(quickActionState({ controllable: true, printActive: false, meteorReachable: true, spittoonMm: null }).park, "spittoon position unknown");
});

// 2026-12-11 extra quick actions: Home recoater, Stop motion (confirm during a print — never locked),
// and Heater off / Cancel clean / Clear fault shown only when they apply.
const X = { connected: true, controllable: true, printActive: false, heaterOn: false as boolean | null, cleanRunning: false, faulted: false };

test("home recoater is gated like home printhead", () => {
  assert.equal(quickExtras(X).homeRecoater, null);
  assert.equal(quickExtras({ ...X, printActive: true }).homeRecoater, "locked during a print");
  assert.equal(quickExtras({ ...X, controllable: false }).homeRecoater, "take control (ARM) first");
});

test("stop motion works during a print but asks to confirm there", () => {
  assert.equal(quickExtras(X).stop, null);
  assert.equal(quickExtras(X).stopConfirm, null);
  const p = quickExtras({ ...X, printActive: true });
  assert.equal(p.stop, null);
  assert.match(p.stopConfirm ?? "", /Abort/);
  // same rule as Control's STOP: needs a connection, not control (a stop must never be harder to reach)
  assert.equal(quickExtras({ ...X, controllable: false }).stop, null);
  assert.equal(quickExtras({ ...X, connected: false, controllable: false }).stop, "connect a controller first");
});

test("heater off, cancel clean and clear fault show only when they apply", () => {
  assert.deepEqual([quickExtras(X).heaterOff, quickExtras(X).cancelClean, quickExtras(X).clearFault], [false, false, false]);
  assert.equal(quickExtras({ ...X, heaterOn: true }).heaterOff, true);
  assert.equal(quickExtras({ ...X, heaterOn: null }).heaterOff, false);
  assert.equal(quickExtras({ ...X, cleanRunning: true }).cancelClean, true);
  assert.equal(quickExtras({ ...X, faulted: true }).clearFault, true);
});

// Review (2026-12-11): Edit page must never lock out Stop motion; every other quick button is inert while editing.
test("in Edit page only Stop motion stays clickable", () => {
  assert.equal(quickButtonDisabled("stop", true, null), false);
  assert.equal(quickButtonDisabled("stop", true, "connect a controller first"), true);
  for (const id of ["spit", "clean", "park", "homePrinthead", "homeRecoater", "heaterOff", "cancelClean", "clearFault"]) {
    assert.equal(quickButtonDisabled(id, true, null), true, id);
    assert.equal(quickButtonDisabled(id, false, null), false, id);
  }
});

// Lab 2026-12-15: "the values in the jet tool need to be retained after closing" — saved as typed,
// not only when JET/CLEAN is pressed.
test("rememberTyped saves a typed number right away and ignores blanks / junk", async () => {
  const { rememberTyped, loadQuickDefaults } = await import("./quick_actions.ts");
  const m = new Map<string, string>();
  const store = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
  rememberTyped(store, "spitCount", "1500");
  rememberTyped(store, "cleanS", "12.5");
  rememberTyped(store, "cleanHz", "");
  rememberTyped(store, "cleanHz", "abc");
  // 7 kHz: just under the print waveform's 7.1 kHz limit (10 kHz was overclocked, lab 2026-12-17)
  assert.deepEqual(loadQuickDefaults(store), { spitCount: 1500, cleanS: 12.5, cleanHz: 7000 });
});

// Matt 2026-12-17: parked for nozzle maintenance = hands at the head; nothing on the bar moves.
test("parked for maintenance: the bar's moving buttons say why they're locked", async () => {
  const { quickActionState, quickExtras } = await import("./quick_actions.ts");
  const why = "nozzle maintenance: press DONE first";
  assert.deepEqual(
    quickActionState({ controllable: true, printActive: false, meteorReachable: true, spittoonMm: 0, maintenance: true }),
    { spit: why, clean: why, park: why, home: why });
  const x = quickExtras({ connected: true, controllable: true, printActive: false, heaterOn: false, cleanRunning: false, faulted: false, maintenance: true });
  assert.equal(x.homeRecoater, why);
  assert.equal(x.stop, null); // Stop motion is never locked out
  // not parked: unchanged
  assert.equal(quickActionState({ controllable: true, printActive: false, meteorReachable: true, spittoonMm: 0 }).park, null);
});
