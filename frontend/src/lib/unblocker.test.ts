import { test } from "node:test";
import assert from "node:assert/strict";
import {
  AGITATE_MAX_HZ, agitateHz, burstFires, burstProblem, detailText, inkEstimate, overclockNote, overclockOf,
  UNBLOCKER_PRESETS, voltageSteps,
} from "./unblocker.ts";
import { ApiError } from "./api.ts";

test("error detail: the backend's overclock object reads as its message", () => {
  assert.equal(detailText("plain"), "plain");
  assert.equal(detailText({ overclock: true, message: "overclocked: 9 kHz…" }), "overclocked: 9 kHz…");
  assert.equal(detailText({ a: 1 }), '{"a":1}');
});

test("overclockOf picks the overclock 409 out of an API error", () => {
  const e = new ApiError(409, "409 overclocked", { overclock: true, message: "overclocked: x", freq_hz: 9000, max_hz: 7102 });
  assert.deepEqual(overclockOf(e), { message: "overclocked: x", freqHz: 9000, maxHz: 7102 });
  assert.equal(overclockOf(new ApiError(409, "409 busy", "busy")), null);
  assert.equal(overclockOf(new Error("x")), null);
});

test("overclock note explains why and what it means", () => {
  assert.equal(overclockNote(7000, 7102), null);
  assert.equal(overclockNote(9000, null), null); // unknown limit: no claim
  const n = overclockNote(9000, 7102)!;
  assert.match(n.title, /9 kHz/);
  assert.match(n.title, /7\.10 kHz/);
  assert.match(n.why, /waveform/);
  assert.match(n.means, /fewer/i);
  assert.match(n.fix, /7\.10 kHz or less/);
});

test("burst fires and the per-spit limit", () => {
  assert.equal(burstFires(1.4, 44000), 61600);
  assert.equal(burstProblem(1.4, 44000, 46875), null);
  assert.match(burstProblem(1.5, 46000, 46875)!, /65,535/);
  assert.match(burstProblem(1.4, 9000, 7102)!, /overclocked/);
  assert.match(burstProblem(1.4, 7000, null)!, /clock period/);
});

test("voltage steps: print V, 23, 25, then the head's limit; never above it", () => {
  assert.deepEqual(voltageSteps(21, 26.6), [21, 23, 25, 26.6]);
  assert.deepEqual(voltageSteps(24, 26.6), [24, 25, 26.6]);
  assert.deepEqual(voltageSteps(26, 26.6), [26, 26.6]);
  assert.deepEqual(voltageSteps(21, null), [21]); // limit unknown: no raising
  assert.deepEqual(voltageSteps(21, 24), [21, 23, 24]);
});

test("ink estimate: binary is exact, multi-level is a range", () => {
  assert.deepEqual(inkEstimate(61600, 2, 6), { lo: 0.739, hi: 0.739 });
  const r = inkEstimate(9800, 7, 6);
  assert.equal(r.lo, 0.118);
  assert.equal(r.hi, 0.706);
});

test("agitate never goes above 5 kHz", () => {
  assert.equal(AGITATE_MAX_HZ, 5000);
  assert.equal(agitateHz(9000), 5000);
  assert.equal(agitateHz(3000), 3000);
  assert.equal(agitateHz(10), 82);
});

test("presets: R1 and R2 first, each says what it's for", () => {
  assert.deepEqual(UNBLOCKER_PRESETS.map((p) => p.key), ["R1", "R2", "R2b", "R0"]);
  const r2 = UNBLOCKER_PRESETS.find((p) => p.key === "R2")!;
  assert.equal(r2.freqHz, 44000);
  assert.equal(r2.slotKind, "binary");
  for (const p of UNBLOCKER_PRESETS) assert.ok(p.why.length > 20);
});

test("load waveform: pair the picked .txt with its .plt, or say what's missing", async () => {
  const { pairWaveformFiles, unblockSummary } = await import("./unblocker.ts");
  assert.deepEqual(pairWaveformFiles(["ZZ01-A.plt", "ZZ01-A.txt"]), { txt: 1, plt: 0, error: null });
  assert.deepEqual(pairWaveformFiles(["ZZ01-A.txt"]), { txt: 0, plt: null, error: null });
  assert.match(pairWaveformFiles(["ZZ01-A.plt"]).error!, /\.txt/);
  assert.match(pairWaveformFiles(["a.txt", "b.txt"]).error!, /one/);
  assert.match(pairWaveformFiles(["ZZ01-A.txt", "ZZ02-B.plt"]).error!, /same name/);
  assert.equal(unblockSummary(null), null);
  assert.equal(unblockSummary({ slot: 11, id: "ZZ01", maxHz: 46875, cap: 26.6 }),
    "Waveform #11 ZZ01 · 44 kHz · 5 × 1.4 s bursts, 5 s rests · each head at its limit (26.6 V) · ≈ 3.7 mL");
});
