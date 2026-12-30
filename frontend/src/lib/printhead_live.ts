import type { MeteorHealth, MeteorSafety, MeteorSwaths } from "./api.ts";
import { mutedSummary } from "./mute.ts";
import type { NozzleMissing, NozzleUsage } from "./nozzle_coverage.ts";

/** Meteor › Printhead live: what the head is printing right now, and how it is. */
export type Tone = "ok" | "warn" | "err" | "";
export type Chip = { key: string; label: string; value: string; tone: Tone };

const inLayer = (m: NozzleMissing, layer: number) => (m.layers as number[][]).some(([a, b]) => layer >= a && layer <= b);

/** The nozzle band the slice page `cadLayer` uses, and the missing nozzles that fall inside the part
 *  on that layer. null when the job/layer isn't known. */
export function layerBand(u: NozzleUsage | null, cadLayer: number | null):
  { first: number | null; last: number | null; used: number; dead: NozzleMissing[] } | null {
  if (!u || cadLayer == null) return null;
  const l = u.layers.find((x) => x.layer === cadLayer);
  if (!l) return null;
  return { first: l.first_nozzle, last: l.last_nozzle, used: l.nozzles_used, dead: u.missing.filter((m) => m.hits_part && inLayer(m, cadLayer)) };
}

export function healthChips(h: MeteorHealth | null, s: MeteorSafety | null, sw: MeteorSwaths | null): Chip[] {
  const now = h?.now ?? Date.now() / 1000;
  const last = h?.history.length ? h.history[h.history.length - 1].temps : {};
  const temps = Object.values(last);
  const hottest = temps.length ? Math.max(...temps) : null;
  const limit = h?.rules.temp_limit_c ?? null;
  const recentErr = (h?.events ?? []).filter((e) => e.kind === "error" && now - e.t <= 600).length;
  const wd = h?.watchdog;
  const muted = mutedSummary(s);
  const hz = sw?.encoder.frequency_hz;
  return [
    { key: "meteor", label: "Meteor", value: h == null ? "—" : h.reachable ? "connected" : "unreachable", tone: h == null ? "" : h.reachable ? "ok" : "err" },
    { key: "temp", label: "head temp", value: hottest == null ? "—" : `${hottest.toFixed(1)} °C`,
      tone: hottest == null ? "" : limit != null && hottest >= limit ? "err" : limit != null && hottest >= limit - 3 ? "warn" : "ok" },
    { key: "errors", label: "PrintEngine errors", value: h == null ? "—" : recentErr ? `${recentErr} kind${recentErr === 1 ? "" : "s"} in 10 min` : "none", tone: recentErr ? "err" : h == null ? "" : "ok" },
    { key: "mute", label: "mute", value: s == null ? "—" : muted ? muted.replace(/^Printing blank: /, "").replace(/ \(HDC [^)]*\)/g, "").replace(/\.$/, "") + " blank" : "nothing muted", tone: muted ? "warn" : s == null ? "" : "ok" },
    { key: "watchdog", label: "power watchdog",
      value: !wd ? "—" : !wd.enabled ? "off" : wd.armed && wd.last_renewal != null ? `armed · ${Math.max(0, Math.round(now - wd.last_renewal))} s ago` : `not renewing${wd.last_error ? `: ${wd.last_error}` : ""}`,
      tone: !wd || !wd.enabled ? "" : wd.armed ? "ok" : "err" },
    { key: "encoder", label: "fire frequency", value: hz == null ? "—" : hz >= 1000 ? `${(hz / 1000).toFixed(2)} kHz` : `${hz} Hz`, tone: "" },
  ];
}
