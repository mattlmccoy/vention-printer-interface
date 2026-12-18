// Live link to the IDS (ink delivery system) GUI, which runs in another tab of the same browser
// profile and the same origin (https://mattlmccoy.github.io/ids-gui/), so the tabs talk over a
// BroadcastChannel: no operator endpoint, no network. The IDS tab owns the controller; it publishes
// a status about once a second and only executes our commands while its operator has switched on
// "Allow printer console control". Protocol: ids-gui/js/printer-link.js.

export const IDS_CHANNEL = "ids-printer-link";
export const IDS_LINK_VERSION = 1;
/** No status for this long = the IDS tab is closed, frozen or not connected. */
export const IDS_STALE_MS = 5000;
export const IDS_ACK_TIMEOUT_MS = 6000;

export interface IdsStatus {
  v: number;
  type: "status";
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

export type IdsLevel = "none" | "warnv" | "bad";

/** A real alarm (not a NO_ERROR form). */
export function idsAlarmActive(alarm: string | undefined): boolean {
  const a = String(alarm ?? "").trim();
  return a !== "" && !a.toUpperCase().endsWith("NO_ERROR");
}

export function idsStale(s: IdsStatus | null, now: number): boolean {
  return !s || s.connection === "CLOSED" || now - s.at > IDS_STALE_MS;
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

interface ChannelLike {
  postMessage(message: unknown): void;
  addEventListener(type: "message", listener: (event: { data: unknown }) => void): void;
  removeEventListener(type: "message", listener: (event: { data: unknown }) => void): void;
  close(): void;
}

/** Channel wrapper: status subscription plus request/ack commands with a timeout. */
export function createIdsClient(channel: ChannelLike, onStatus: (s: IdsStatus) => void, timeoutMs = IDS_ACK_TIMEOUT_MS) {
  const pending = new Map<string, (ack: IdsAck) => void>();
  const listener = (event: { data: unknown }) => {
    const m = event.data as { v?: number; type?: string; id?: string; ok?: boolean; message?: string } | null;
    if (!m || m.v !== IDS_LINK_VERSION) return;
    if (m.type === "status") onStatus(m as unknown as IdsStatus);
    if (m.type === "ack" && m.id && pending.has(m.id)) {
      const done = pending.get(m.id)!;
      pending.delete(m.id);
      done({ ok: !!m.ok, message: String(m.message ?? "") });
    }
  };
  channel.addEventListener("message", listener);
  let seq = 0;
  return {
    hello() { channel.postMessage({ v: IDS_LINK_VERSION, type: "hello" }); },
    send(command: IdsCommand, value?: unknown): Promise<IdsAck> {
      const id = `vpi-${Date.now().toString(36)}-${++seq}`;
      return new Promise((resolve) => {
        const timer = setTimeout(() => {
          if (!pending.has(id)) return;
          pending.delete(id);
          resolve({ ok: false, message: "No connected IDS answered. Is the IDS tab open and connected?" });
        }, timeoutMs);
        pending.set(id, (ack) => { clearTimeout(timer); resolve(ack); });
        channel.postMessage({ v: IDS_LINK_VERSION, type: "command", id, command, value });
      });
    },
    close() { channel.removeEventListener("message", listener); channel.close(); },
  };
}
