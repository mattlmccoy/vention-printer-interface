// Live link to the IDS (ink delivery system) GUI. The IDS GUI runs on https://mattlmccoy.github.io
// and owns the controller; this console runs on the operator (http://127.0.0.1:8020 on the lab PC).
// Different origins, so the IDS GUI posts its status to the operator about once a second
// (POST /api/ids/bridge) and picks up the commands we queue there in the reply. We only talk to
// our own operator: GET /api/ids/status, POST /api/ids/commands, GET /api/ids/commands/{id}.
// The IDS GUI runs a command only while its operator has switched on "Allow printer console
// control". Protocol: ids-gui/js/printer-link.js + backend api/ids_bridge_routes.py.

/** No status for this long = the IDS GUI is closed, frozen, not connected or cannot reach us. */
export const IDS_STALE_MS = 5000;
/** The operator gives up on a command after 10 s (not picked up) or 20 s (no answer). */
export const IDS_ACK_TIMEOUT_MS = 25_000;
export const IDS_RESULT_POLL_MS = 400;

export interface IdsStatus {
  v: number;
  type: "status";
  /** Local time of the snapshot: now minus the operator-measured age (no shared clock needed). */
  at: number;
  connection: string; // CONNECTED | RECONNECTING | DISCONNECTED | ERROR | SIMULATION | CLOSED
  simulation?: boolean;
  controlAllowed?: boolean;
  run?: 0 | 1 | null;
  purge?: 0 | 1 | null;
  flush?: 0 | 1 | null;
  drain?: 0 | 1 | null;
  fluidC?: number | null;
  auxC?: number | null;
  auxRelay?: 0 | 1 | null;
  vacuum?: number | null;
  vacuumSetpoint?: number | null;
  flowSetpoint?: number | null;
  fluidTargetC?: number | null;
  maxHeaterC?: number | null;
  weir?: 0 | 1 | null;
  weirOvf?: 0 | 1 | null;
  inputPump?: 0 | 1 | null;
  alarm?: string;
  tempControl?: { enabled: boolean; targetC: number; maxC: number } | null;
}

export type IdsCommand =
  | "run" | "stop" | "stop_drain" | "all_modes_off"
  | "set_vacuum" | "set_flow" | "set_temperature" | "set_max_heater"
  | "temp_control";

export interface IdsAck { ok: boolean; message: string }

/** GET /api/ids/status */
export interface IdsBridgeStatus { status: Omit<IdsStatus, "at"> & { at?: number } | null; age_s: number | null }
/** GET /api/ids/commands/{id} */
export interface IdsCommandResult { id: string; state: "queued" | "sent" | "done" | "expired"; ok: boolean | null; message: string }

export type IdsLevel = "none" | "warnv" | "bad";

/** A real alarm (not a NO_ERROR form). */
export function idsAlarmActive(alarm: string | undefined): boolean {
  const a = String(alarm ?? "").trim();
  return a !== "" && !a.toUpperCase().endsWith("NO_ERROR");
}

export function idsStale(s: IdsStatus | null, now: number): boolean {
  return !s || s.connection === "CLOSED" || now - s.at > IDS_STALE_MS;
}

/** The operator's reply as a status stamped in local time. */
export function idsFromBridge(r: IdsBridgeStatus, now: number): IdsStatus | null {
  if (!r.status || r.age_s === null) return null;
  return { ...r.status, at: now - r.age_s * 1000 } as IdsStatus;
}

const f1 = (n: number | null | undefined) => (typeof n === "number" ? n.toFixed(1) : "—");
const ud = (b: 0 | 1 | null | undefined) => (b === 1 ? "UP" : b === 0 ? "DOWN" : "—");

/** One status-bar segment. Family rule: never green; faults red, unknown/stale amber. */
export function idsSegment(s: IdsStatus | null, now: number): { label: string; value: string; level: IdsLevel } {
  if (idsStale(s, now)) return { label: "IDS", value: "no data", level: "warnv" };
  const st = s as IdsStatus;
  if (st.connection !== "CONNECTED" && st.connection !== "SIMULATION") return { label: "IDS", value: st.connection.toLowerCase(), level: "bad" };
  const value = `fluid ${f1(st.fluidC)}°C · vac ${f1(st.vacuum)} (sp ${st.vacuumSetpoint ?? "—"}) · weir ${ud(st.weir)}/OVF ${ud(st.weirOvf)}${st.run === 1 ? " · run" : ""}`;
  if (idsAlarmActive(st.alarm)) return { label: "IDS", value: `${st.alarm} · ${value}`, level: "bad" };
  // Weir overflow float up = overflow: R17 cuts vacuum. Down is the normal state.
  if (st.weirOvf === 1) return { label: st.simulation ? "IDS (SIM)" : "IDS", value, level: "bad" };
  return { label: st.simulation ? "IDS (SIM)" : "IDS", value, level: st.simulation ? "warnv" : "none" };
}

export interface IdsBridgeClient {
  idsQueue(command: string, value?: unknown): Promise<{ id: string }>;
  idsResult(id: string): Promise<IdsCommandResult>;
}

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Queue a command at the operator and wait for the IDS GUI's answer. Never throws. */
export async function sendIdsCommand(
  client: IdsBridgeClient, command: IdsCommand, value?: unknown,
  opts: { pollMs?: number; timeoutMs?: number; sleep?: (ms: number) => Promise<void> } = {},
): Promise<IdsAck> {
  const pollMs = opts.pollMs ?? IDS_RESULT_POLL_MS;
  const timeoutMs = opts.timeoutMs ?? IDS_ACK_TIMEOUT_MS;
  const sleep = opts.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  let id: string;
  try { id = (await client.idsQueue(command, value)).id; } catch (e) { return { ok: false, message: `The operator did not take it: ${errText(e)}` }; }
  for (let waited = 0; waited <= timeoutMs; waited += pollMs) {
    await sleep(pollMs);
    try {
      const r = await client.idsResult(id);
      if (r.state === "done" || r.state === "expired") return { ok: !!r.ok, message: r.message };
    } catch { /* operator blip: keep waiting */ }
  }
  return { ok: false, message: "No answer from the IDS screen." };
}
