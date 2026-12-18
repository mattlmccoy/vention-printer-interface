import { test } from "node:test";
import assert from "node:assert/strict";
import { createIdsClient, idsSegment, idsAlarmActive, idsStale, type IdsStatus } from "./ids_link.ts";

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

test("commands resolve with the IDS ack, or time out with a clear message", async () => {
  type L = (e: { data: unknown }) => void;
  const listeners = new Set<L>();
  const sent: Array<{ id: string; command: string; value?: unknown }> = [];
  const channel = {
    postMessage: (m: unknown) => { sent.push(m as { id: string; command: string }); },
    addEventListener: (_t: "message", l: L) => { listeners.add(l); },
    removeEventListener: (_t: "message", l: L) => { listeners.delete(l); },
    close: () => {},
  };
  const statuses: IdsStatus[] = [];
  const client = createIdsClient(channel, (s) => statuses.push(s), 50);
  const pending = client.send("set_vacuum", 30);
  const req = sent.at(-1)!;
  assert.equal(req.command, "set_vacuum");
  for (const l of listeners) l({ data: { v: 1, type: "ack", id: req.id, ok: true, message: "Vacuum_SETPOINT set to 30." } });
  assert.deepEqual(await pending, { ok: true, message: "Vacuum_SETPOINT set to 30." });
  for (const l of listeners) l({ data: status() });
  assert.equal(statuses.length, 1);
  assert.match((await client.send("run")).message, /No connected IDS answered/);
});
