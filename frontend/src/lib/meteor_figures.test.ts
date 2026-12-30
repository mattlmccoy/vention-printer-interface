import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { healthFigures, liveFigures, nozzleFigures, operateFigures, setupFigures, type Fig } from "./meteor_figures.ts";

// Captured from the lab PC through the Mac relay, 2026-12-09 (idle: no job, controller off).
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const fx: any = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures/meteor_20261209.json"), "utf8"));
const vs = (f: Fig[]) => f.map((x) => `${x.k}=${x.v}`);

test("every tab has exactly four figures", () => {
  for (const f of [
    liveFigures({ print: fx.print, swaths: fx.swaths, encoder: fx.encoder }),
    operateFigures({ tel: fx.telemetry, ov: fx.overview, safety: fx.safety }),
    healthFigures(fx.health),
    nozzleFigures({ cal: fx.calibration, headType: fx.config.head_type, usage: null }),
    setupFigures({ cfg: fx.config, tel: fx.telemetry, encoder: fx.encoder }),
  ]) assert.equal(f.length, 4);
});

test("live, idle lab PC: no print, no Meteor job, 0 Hz, and why there is no encoder fit", () => {
  const f = liveFigures({ print: fx.print, swaths: fx.swaths, encoder: fx.encoder });
  assert.deepEqual(vs(f), ["Layer=—", "Swaths=—", "Fire frequency=0 Hz", "Encoder fit=no fit"]);
  assert.equal(f[0].sub, "no print running");
  assert.equal(f[1].sub, "no Meteor job");
  assert.equal(f[2].sub, "0 product detects");
  assert.equal(f[3].sub, "no gantry samples — connect the controller");
});

test("live while printing shows layer of total and swaths printed (derived from the capture)", () => {
  const print = { ...fx.print, state: "running", layer: 12, n_layers: 40, step_index: 2, n_steps: 7 };
  const swaths = { ...fx.swaths, jobid: "j1", swaths_required: 4, swaths: [
    { index: 1, printed: true, loaded: true }, { index: 2, printed: true, loaded: true },
    { index: 3, printed: false, loaded: true }, { index: 4, printed: false, loaded: false }] };
  const f = liveFigures({ print, swaths, encoder: fx.encoder });
  assert.deepEqual(vs(f).slice(0, 2), ["Layer=12 of 40", "Swaths=2 of 4"]);
  assert.equal(f[0].sub, "step 3 of 7");
  assert.equal(f[1].sub, "printing swath 3");
});

test("operate, idle: not at the spittoon, no spit yet, empty queue, nothing muted", () => {
  const f = operateFigures({ tel: fx.telemetry, ov: fx.overview, safety: fx.safety });
  assert.deepEqual(vs(f), ["At spittoon=no", "Last spit=none", "Queue=empty", "Muted=none"]);
  assert.equal(f[0].sub, "printhead position unknown");
  assert.equal(f[3].sub, "E-STOP does not stop the heads");
});

test("health matches the old Head health strip on real data", () => {
  const f = healthFigures(fx.health);
  assert.deepEqual(vs(f), ["Head temperature=21.5 °C", "Heads=1", "Power watchdog=off", "Errors today=0"]);
  assert.equal(f[0].sub, "PCC1 · HDC1 · head 1");
  assert.equal(f[1].sub, "read every 5 s");
});

test("errors today counts different messages and says so", () => {
  const now = fx.health.now;
  const e = { t: now, kind: "error", text: "open failed", action: "logged only", paused: false, extra: {}, count: 5000 };
  const f = healthFigures({ ...fx.health, events: [e, { ...e, text: "head fault", count: 1, paused: true }] } as typeof fx.health);
  assert.equal(vs(f)[3], "Errors today=2");
  assert.equal(f[3].sub, "different messages · 1 paused the print");
});

test("nozzles: Meteor's empty missing list, the head voltage, and no job analysed yet", () => {
  const f = nozzleFigures({ cal: fx.calibration, headType: fx.config.head_type, usage: null });
  assert.deepEqual(vs(f), ["Missing nozzles=0", "Head voltage=26.0 V", "Nozzles used=—", "Under the part=—"]);
  assert.equal(f[2].sub, "pick a job below");
});

test("setup: unknown config values say so instead of looking like 'off'", () => {
  const f = setupFigures({ cfg: fx.config, tel: fx.telemetry, encoder: fx.encoder });
  assert.deepEqual(vs(f), ["Waveforms=3", "Live voltages=not set", "Encoder cal=none", "Spit / tickle=9000 Hz"]);
  assert.equal(f[0].sub, "slots 1, 11, 21");
  assert.equal(f[2].sub, "run the sweep below");
});

test("nothing read yet never looks healthy", () => {
  for (const f of [
    liveFigures({ print: null, swaths: null, encoder: null }),
    operateFigures({ tel: null, ov: null, safety: null }),
    healthFigures(null),
    nozzleFigures({ cal: null, headType: null, usage: null }),
    setupFigures({ cfg: null, tel: null, encoder: null }),
  ]) for (const x of f) { assert.equal(x.v, "—"); assert.notEqual(x.tone, "ok"); }
});
