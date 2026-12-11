import { test } from "node:test";
import assert from "node:assert/strict";
import { compilePrint, DEFAULT_PLAN, PRINTHEAD, validate, type PrintSettings } from "./print_settings.ts";
import { cleanFires, cleanMeteorMessage, headTargets, formatMissing, formatVoltages, headVoltageCapNote, headVoltageMax, meteorOffWarning, parseMissing, parseVoltages, runHeadsLines, spitDurationS, spitMode, voltageLabels } from "./meteor.ts";

test("spit button mode follows the print state", () => {
  assert.equal(spitMode(null, false), "idle");
  assert.equal(spitMode("done", true), "idle");
  assert.equal(spitMode("running", true), "queue");
  assert.equal(spitMode("running", false), "blocked");
  assert.equal(spitMode("paused", false), "paused");
});

test("head voltage strings round-trip, blanks keep 'use existing'", () => {
  const v = parseVoltages("26.0,0.8,,1.8,1.6,0.0,0.0,0.0");
  assert.deepEqual(v, [26, 0.8, null, 1.8, 1.6, 0, 0, 0]);
  assert.equal(formatVoltages(v), "26,0.8,,1.8,1.6,0,0,0");
  assert.deepEqual(parseVoltages(""), []);
  assert.deepEqual(voltageLabels("Xaar200X", 6).slice(0, 2), ["head voltage (V)", "row A adj (V)"]);
  assert.equal(voltageLabels("Xaar200X", 8)[7], "entry 8");
});

test("missing nozzles parse, dedupe and sort", () => {
  assert.deepEqual(parseMissing("1:50, 2:2300, junk, 0:4"), [{ head: 1, nozzle: 50 }, { head: 2, nozzle: 2300 }]);
  assert.equal(formatMissing([{ head: 2, nozzle: 9 }, { head: 1, nozzle: 50 }, { head: 1, nozzle: 50 }]), "1:50,2:9");
});

test("spit duration", () => {
  assert.equal(spitDurationS(900, 9000), 0.1);
  assert.equal(spitDurationS(800, null), 0.1);
});


const meteorPlan = (patch: Partial<PrintSettings> = {}): PrintSettings => ({
  ...DEFAULT_PLAN,
  thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
  printing: { ...DEFAULT_PLAN.printing, layer_thickness_mm: 1, feed_thickness_mm: 0.4, n_layers: 2 },
  postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
  meteor_control: true, spit_count: 300, purge_position_mm: 5,
  ...patch,
});
const METEOR = new Set(["meteor_arm", "meteor_spit", "meteor_trigger", "meteor_confirm", "meteor_end"]);

test("compile mirror: meteor off adds nothing; on matches the backend sequence", () => {
  assert.equal(compilePrint(DEFAULT_PLAN).filter((s) => METEOR.has(s.kind)).length, 0);
  const steps = compilePrint(meteorPlan());
  assert.deepEqual(steps.filter((s) => METEOR.has(s.kind)).map((s) => s.kind), [
    "meteor_arm", "meteor_spit", "meteor_trigger", "meteor_confirm",
    "meteor_spit", "meteor_trigger", "meteor_confirm", "meteor_end",
  ]);
  for (const s of steps.filter((x) => x.kind === "meteor_spit")) {
    assert.equal(steps[s.index - 2].kind, "move_abs");
    assert.equal(steps[s.index - 2].axis, PRINTHEAD);
    assert.equal(steps[s.index - 2].value, 5); // purge_position_mm honoured (spittoon)
    assert.equal(steps[s.index + 1].label, "spit settle");
  }
  for (const s of steps.filter((x) => x.kind === "meteor_trigger")) {
    assert.equal(steps[s.index + 1].value, DEFAULT_PLAN.printhead_end_mm);
    assert.equal(steps[s.index + 3].kind, "meteor_confirm");
  }
});

test("compile mirror: purge position is honoured without meteor too; multipass allowed under meteor", () => {
  const p = { ...DEFAULT_PLAN, purge_dwell_s: 1, purge_position_mm: 12 };
  const purge = compilePrint(p).find((s) => s.label === "nozzle purge")!;
  assert.equal(compilePrint(p)[purge.index - 2].value, 12);
  assert.deepEqual(validate(meteorPlan({ n_jet_passes: 2 })), []);
  assert.deepEqual(validate(meteorPlan()), []);
});

test("compile mirror: a software PD parks at one place before every pass", () => {
  const p = meteorPlan({ meteor_trigger: "force_pd", pd_park_mm: 120, n_jet_passes: 2 });
  const steps = compilePrint(p);
  const trig = steps.filter((s) => s.kind === "meteor_trigger");
  assert.ok(trig.length >= 2);
  for (const t of trig) {
    assert.equal(t.value, 120);
    assert.equal(steps[t.index - 2].label, "PD park");
    assert.equal(steps[t.index - 2].value, 120);
  }
  assert.ok(validate(meteorPlan({ meteor_trigger: "force_pd", pd_park_mm: 950 })).some((r) => r.includes("software-PD park")));
  assert.ok(compilePrint(meteorPlan({ n_jet_passes: 2 })).filter((s) => s.kind === "meteor_trigger").every((t) => t.value === null));
});

test("meteor log messages are stripped of their prefix", () => {
  assert.equal(cleanMeteorMessage("[04994] 08-12-2026 11:26:11.086 [APP] *** Invalid row in GetVDefault"), "Invalid row in GetVDefault");
  assert.equal(cleanMeteorMessage("plain"), "plain");
});

test("head targets and clean fires", () => {
  const t = headTargets([{ pcc: 1, hdc: 1, used: true }, { pcc: 1, hdc: 2, used: false }]);
  assert.deepEqual(t.map((x) => x.label), ["All heads", "HDC 1:1"]);
  assert.equal(cleanFires(3, 9000), 27000);
});

test("meteor-off warning only when the Remote API is up and the print won't drive it", () => {
  assert.match(meteorOffWarning({ remote_api: true }, false) ?? "", /Meteor control is off/);
  assert.equal(meteorOffWarning({ remote_api: true }, true), null);
  assert.equal(meteorOffWarning({ remote_api: false }, false), null);
  assert.equal(meteorOffWarning(null, false), null);
});

test("a run's head line names the waveform and the per-channel voltages", () => {
  assert.deepEqual(runHeadsLines(null), []);
  assert.deepEqual(runHeadsLines([{ pcc: 1, hdc: 1, waveform: "GC44-Aquinox6-7LCB-CONFIDENTIAL.txt", head_voltage: 27, voltage_adj: [2.125, 2, 1.625, 1.375] }]),
    ["HDC 1:1 · GC44-Aquinox6-7LCB · 27 V (29.1 / 29 / 28.6 / 28.4)"]);
  assert.deepEqual(runHeadsLines([{ pcc: 1, hdc: 2, waveform: null, head_voltage: 21, voltage_adj: [0, 0] }]),
    ["HDC 1:2 · waveform ? · 21 V"]);
  assert.deepEqual(runHeadsLines([{ pcc: 1, hdc: 1, waveform: "HL03-Aquinox6-7LCB-CONFIDENTIAL.txt", head_voltage: 27, voltage_adj: [0, 0], max_drive_v: 29.375, drive_limit_v: 29 }]),
    ["HDC 1:1 · HL03-Aquinox6-7LCB · 27 V · ⚠ 29.38 V over the 29 V limit"]);
  assert.deepEqual(runHeadsLines([{ pcc: 1, hdc: 1, waveform: null, head_voltage: 26, voltage_adj: [0], max_drive_v: 28.375, drive_limit_v: 29 }]),
    ["HDC 1:1 · waveform ? · 26 V"]);
});

test("the Meteor page caps a head's voltage where an ASIC would pass its drive limit", () => {
  const drive = { limit_v: 29, row: 1, voffset: 2.125, ptrim: 0.25, max_head_voltage: 26.6 };
  assert.equal(headVoltageMax(30, drive), 26.6);
  assert.equal(headVoltageMax(30, { max_head_voltage: 31 }), 30);
  assert.equal(headVoltageMax(30, undefined), 30);
  assert.equal(headVoltageCapNote(30, drive), "max 26.6 V: row 1 runs +2.125 V offset +0.25 V trim above it, and each ASIC is limited to 29 V");
  assert.equal(headVoltageCapNote(30, { ...drive, ptrim: 0 }), "max 26.6 V: row 1 runs +2.125 V offset above it, and each ASIC is limited to 29 V");
  assert.equal(headVoltageCapNote(30, { ...drive, max_head_voltage: 30 }), null);
  assert.equal(headVoltageCapNote(30, null), null);
});
