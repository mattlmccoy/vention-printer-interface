import assert from "node:assert/strict";
import { test } from "node:test";
import { ago, axisPct, fmtHz, headLabel, swathProgress, tempBars, type SwathRow, type TempPoint } from "./meteorHealth.ts";

test("tempBars buckets one head over the window, newest right", () => {
  const now = 3600;
  const hist: TempPoint[] = [
    { t: 10, temps: { "1:1:1": 20 } },
    { t: 20, temps: { "1:1:1": 22 } }, // same first bucket -> averaged
    { t: 3599, temps: { "1:1:1": 30, "1:2:1": 99 } },
    { t: -5, temps: { "1:1:1": 80 } }, // before the window: ignored
  ];
  const { bars, lo, hi } = tempBars(hist, "1:1:1", now, { n: 4 });
  assert.equal(bars.length, 4);
  assert.equal(bars[0].temp, 21);
  assert.equal(bars[1].temp, null);
  assert.equal(bars[3].temp, 30);
  assert.equal(lo, 19);
  assert.equal(hi, 32);
  assert.equal(bars[3].pct, 85);
  assert.equal(bars[1].pct, 0);
});

test("tempBars widens the axis to show the alarm limit", () => {
  const { hi } = tempBars([{ t: 100, temps: { a: 21 } }], "a", 200, { n: 2, limit: 45 });
  assert.equal(hi, 47);
  assert.equal(axisPct(45, 19, 47), (26 / 28) * 100);
  assert.equal(axisPct(99, 19, 47), 100);
});

test("ago, fmtHz and headLabel", () => {
  assert.equal(ago(100, null), "never");
  assert.equal(ago(100, 98), "2 s ago");
  assert.equal(ago(1000, 100), "15 min ago");
  assert.equal(fmtHz(8940), "8.94 kHz");
  assert.equal(fmtHz(500), "500 Hz");
  assert.equal(fmtHz(null), "—");
  assert.equal(headLabel("1:1:1"), "PCC1 · HDC1 · head 1");
});

test("swathProgress counts printed swaths and finds the one printing", () => {
  const s = (index: number, state: SwathRow["state"]): SwathRow => ({
    index, reverse: index % 2 === 0, y_px: index * 100, start_px: 0, length_px: 100,
    loaded: state !== "waiting", printed: state === "printed", state,
  });
  assert.deepEqual(swathProgress([s(1, "printed"), s(2, "loaded"), s(3, "waiting")], 4),
    { printed: 1, total: 4, pct: 25, current: 2 });
  assert.deepEqual(swathProgress([], null), { printed: 0, total: 0, pct: 0, current: null });
});
