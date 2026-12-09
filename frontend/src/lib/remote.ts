import type { RemoteStatus } from "./api.ts";

/** One-line state for Settings › Remote access. */
export function remoteStateLabel(st: Pick<RemoteStatus, "state" | "url" | "started_at">, now = Date.now() / 1000): string {
  if (st.state === "running" && st.started_at) {
    const m = Math.max(0, Math.floor((now - st.started_at) / 60));
    return m < 1 ? "on · just started" : m < 120 ? `on · ${m} min` : `on · ${Math.floor(m / 60)} h`;
  }
  if (st.state === "running") return "on";
  if (st.state === "starting") return st.url ? "connecting to Cloudflare…" : "starting…";
  if (st.state === "error") return "problem (see below)";
  return "off";
}
