import { test } from "node:test";
import assert from "node:assert/strict";
import { lockCamera, loadRunLock, saveRunLock, unlockForSetup, newWarnings, type LockTrack } from "./camera_lock.ts";

type S = Record<string, unknown>;
/** A camera with the ELP's documented ranges. `opts` makes it misbehave. Brightness follows the REAL
 *  exposure, which on auto can differ from what the camera reports. */
function cam(opts: { refuse?: string[]; ignore?: string[]; hide?: string[]; caps?: S; realAuto?: number } = {}) {
  const st: S = { exposureMode: "continuous", exposureTime: 156, whiteBalanceMode: "continuous", colorTemperature: 5200, focusMode: "continuous", focusDistance: 151 };
  const log: S[] = [];
  const track: LockTrack = {
    label: "cam",
    getCapabilities: () => opts.caps ?? {
      exposureMode: ["manual", "continuous"], exposureTime: { min: 1, max: 10000, step: 1 },
      whiteBalanceMode: ["manual", "continuous"], colorTemperature: { min: 2800, max: 6500, step: 1 },
      focusMode: ["manual", "continuous"], focusDistance: { min: 0, max: 340, step: 1 },
    },
    getSettings: () => Object.fromEntries(Object.entries(st).filter(([k]) => !opts.hide?.includes(k))),
    applyConstraints: async (c) => {
      const a = ((c as { advanced: S[] }).advanced)[0];
      log.push(a);
      for (const k of Object.keys(a)) if (opts.refuse?.includes(k)) throw new Error(`refused ${k}`);
      for (const [k, v] of Object.entries(a)) if (!opts.ignore?.includes(k)) st[k] = v;
    },
  };
  const real = () => (st.exposureMode === "manual" ? (st.exposureTime as number) : opts.realAuto ?? 156);
  let t = 0;
  const deps = { brightness: () => 130 * (real() / 156) ** (1 / 2.2), sleep: async (ms: number) => { t += ms; }, now: () => t };
  return { track, st, log, deps, elapsed: () => t };
}

test("first still: white balance goes to the fixed value and the settled exposure is frozen", async () => {
  const c = cam();
  const r = await lockCamera(c.track, {}, null, c.deps);
  assert.equal(c.st.whiteBalanceMode, "manual");
  assert.equal(c.st.colorTemperature, 4650);
  assert.equal(c.st.exposureMode, "manual");
  assert.equal(c.st.exposureTime, 156);
  assert.deepEqual([r.report.lock.exposure.status, r.report.lock.white_balance.status, r.report.lock.focus.status], ["locked", "locked", "locked"]);
  assert.deepEqual(r.values, { exposureTime: 156, colorTemperature: 4650 });
});

test("later stills re-apply the same values without going back to auto", async () => {
  const c = cam();
  await lockCamera(c.track, { exposureTime: 999 }, { exposureTime: 300, colorTemperature: 4000 }, c.deps);
  assert.equal(c.st.exposureTime, 300); // the print's own values win over a slider moved mid-print
  assert.equal(c.st.colorTemperature, 4000);
  assert.ok(!c.log.some((a) => a.exposureMode === "continuous" || a.whiteBalanceMode === "continuous"));
  assert.ok(c.elapsed() <= 1000);
});

test("values saved in Camera settings are used for a new print", async () => {
  const c = cam();
  const r = await lockCamera(c.track, { exposureTime: 220, colorTemperature: 5000 }, null, c.deps);
  assert.deepEqual(r.values, { exposureTime: 220, colorTemperature: 5000 });
});

test("a stale auto-exposure reading is corrected until brightness matches", async () => {
  const c = cam({ realAuto: 600 }); // reports 156 while really exposing at 600
  const r = await lockCamera(c.track, {}, null, c.deps);
  assert.ok(Math.abs((r.values.exposureTime ?? 0) - 600) / 600 < 0.25, String(r.values.exposureTime));
  assert.equal(r.report.lock.exposure.status, "locked");
});

test("locking stays inside its time budget so the print's photo wait is not missed", async () => {
  const c = cam();
  let n = 0;
  const r = await lockCamera(c.track, {}, null, { ...c.deps, brightness: () => (n++ % 2 ? 60 : 180) }); // never settles
  assert.ok(c.elapsed() <= 4500, String(c.elapsed()));
  assert.equal(r.report.lock.exposure.status, "refused"); // never settled: not called locked
  assert.equal(r.values.exposureTime, null); // so the next still tries again
  assert.equal(c.st.exposureTime, 156); // and no wild correction toward a noisy target
});

test("a refused setting is reported refused and not remembered for the print", async () => {
  const c = cam({ refuse: ["exposureTime"] });
  const r = await lockCamera(c.track, { exposureTime: 200 }, null, c.deps);
  assert.equal(r.report.lock.exposure.status, "refused");
  assert.equal(r.values.exposureTime, null);
  assert.equal(r.report.lock.white_balance.status, "locked"); // one failure doesn't stop the rest
});

test("a setting the camera accepts but ignores is refused, not locked", async () => {
  const c = cam({ ignore: ["colorTemperature"] });
  const r = await lockCamera(c.track, {}, null, c.deps);
  assert.equal(r.report.lock.white_balance.status, "refused");
  assert.equal(r.report.lock.white_balance.actual, 5200);
});

test("a value the camera won't read back is unknown, and a missing control is unsupported", async () => {
  const hidden = cam({ hide: ["colorTemperature"] });
  assert.equal((await lockCamera(hidden.track, {}, null, hidden.deps)).report.lock.white_balance.status, "unknown");
  const bare = cam({ caps: {} });
  const r = await lockCamera(bare.track, {}, null, bare.deps);
  assert.deepEqual(Object.values(r.report.lock).map((l) => l.status), ["unsupported", "unsupported", "unsupported"]);
  assert.equal(bare.log.length, 0);
});

test("focus is held where it is: the position is never moved", async () => {
  const c = cam();
  await lockCamera(c.track, {}, null, c.deps);
  assert.equal(c.st.focusMode, "manual");
  assert.ok(!c.log.some((a) => "focusDistance" in a));
});

test("setup stills go back to auto after a print, except where a value is saved", async () => {
  const c = cam();
  Object.assign(c.st, { exposureMode: "manual", whiteBalanceMode: "manual" });
  await unlockForSetup(c.track, { colorTemperature: 5000 }, c.deps);
  assert.equal(c.st.exposureMode, "continuous");
  assert.equal(c.st.whiteBalanceMode, "manual");
  const idle = cam();
  await unlockForSetup(idle.track, {}, idle.deps);
  assert.equal(idle.log.length + idle.elapsed(), 0); // already auto: nothing sent, no delay
});

test("a print's lock survives a page reload but not into the next print", () => {
  const m = new Map<string, string>();
  const storage = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); } } as unknown as Storage;
  saveRunLock(storage, "run-a", { exposureTime: 156, colorTemperature: 4650 });
  assert.deepEqual(loadRunLock(storage, "run-a"), { exposureTime: 156, colorTemperature: 4650 });
  assert.equal(loadRunLock(storage, "run-b"), null);
  m.set("vpi.scienceLock", "{broken");
  assert.equal(loadRunLock(storage, "run-a"), null);
});

test("a warning shows when it starts, not on every layer, and again if it comes back", () => {
  const w = { code: "color_drift", text: "x" };
  assert.deepEqual(newWarnings([], [w]), [w]);
  assert.deepEqual(newWarnings(["color_drift"], [w]), []);
  assert.deepEqual(newWarnings([], [w]), [w]);
});
