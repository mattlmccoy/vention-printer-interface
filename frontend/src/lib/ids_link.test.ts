import { test } from "node:test";
import assert from "node:assert/strict";
import { idsFromBridge, idsSegment, idsAlarmActive, idsStale, sendIdsCommand, type IdsCommandResult, type IdsStatus } from "./ids_link.ts";

const status = (over: Partial<IdsStatus> = {}): IdsStatus => ({
  v: 1, type: "status", at: 1_000, connection: "CONNECTED", fluidC: 24.63, vacuum: 24, vacuumSetpoint: 28,
  weir: 1, weirOvf: 0, run: 1, alarm: "RUN-NO_ERROR", ...over,
});

test("status segment never shows green: normal is plain, stale/sim amber, faults red", () => {
  assert.deepEqual(idsSegment(status(), 2_000), { label: "IDS", value: "fluid 24.6°C · vac 24.0 (sp 28) · weir UP/OVF DOWN · run", level: "none" });
  assert.equal(idsSegment(status({ weirOvf: 1 }), 2_000).level, "bad");
  assert.equal(idsSegment(null, 2_000).level, "warnv");
  assert.equal(idsSegment(status(), 7_000).value, "no data");                 // > 5 s old
  assert.equal(idsSegment(status({ connection: "RECONNECTING" }), 2_000).level, "bad");
  assert.equal(idsSegment(status({ alarm: "RUN-HEATER_ERROR" }), 2_000).level, "bad");
  assert.deepEqual([idsSegment(status({ simulation: true, connection: "SIMULATION" }), 2_000).label, idsSegment(status({ simulation: true, connection: "SIMULATION" }), 2_000).level], ["IDS (SIM)", "warnv"]);
  assert.equal(idsAlarmActive("NO_ERROR"), false);
  assert.equal(idsStale(status({ connection: "CLOSED" }), 1_000), true);
});

test("the operator's age becomes a local timestamp (no shared clock)", () => {
  const { at: _ignored, ...raw } = status({ at: 123 });
  assert.equal(idsFromBridge({ status: raw, age_s: 1.5 }, 10_000)?.at, 8_500);
  assert.equal(idsFromBridge({ status: null, age_s: null }, 10_000), null);
  assert.equal(idsStale(idsFromBridge({ status: raw, age_s: 6 }, 10_000), 10_000), true);
});

test("commands resolve with the IDS answer, expiry, or a clear failure", async () => {
  const sleep = async () => {};
  const results: IdsCommandResult[] = [
    { id: "a", state: "queued", ok: null, message: "" },
    { id: "a", state: "sent", ok: null, message: "" },
    { id: "a", state: "done", ok: true, message: "Vacuum_SETPOINT set to 30." },
  ];
  const queued: Array<[string, unknown]> = [];
  const client = {
    idsQueue: async (c: string, v?: unknown) => { queued.push([c, v]); return { id: "a" }; },
    idsResult: async () => results.shift() ?? { id: "a", state: "expired" as const, ok: false, message: "The IDS screen did not pick this up." },
  };
  assert.deepEqual(await sendIdsCommand(client, "set_vacuum", 30, { sleep }), { ok: true, message: "Vacuum_SETPOINT set to 30." });
  assert.deepEqual(queued, [["set_vacuum", 30]]);
  assert.match((await sendIdsCommand(client, "run", undefined, { sleep })).message, /did not pick this up/);

  const down = { idsQueue: async () => { throw new Error("operator unreachable"); }, idsResult: client.idsResult };
  assert.match((await sendIdsCommand(down, "stop", undefined, { sleep })).message, /did not take it: operator unreachable/);

  const silent = { idsQueue: client.idsQueue, idsResult: async (): Promise<IdsCommandResult> => ({ id: "a", state: "sent", ok: null, message: "" }) };
  assert.equal((await sendIdsCommand(silent, "stop", undefined, { sleep, pollMs: 10, timeoutMs: 30 })).message, "No answer from the IDS screen.");
});
