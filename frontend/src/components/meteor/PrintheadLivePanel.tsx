import { useEffect, useState } from "react";
import { api, type MeteorHealth, type MeteorSafety, type MeteorSwaths } from "../../lib/api.ts";
import { headBins, type NozzleUsage } from "../../lib/nozzle_coverage.ts";
import { healthChips, layerBand } from "../../lib/printhead_live.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { useTabActive } from "./tabActive.ts";

const BINS = 200;
const toneColor = { ok: "var(--live)", warn: "var(--warn)", err: "var(--err)", "": undefined } as const;

/** Meteor › Printhead live: one view of what the head is printing now (layer, the nozzle band that
 *  layer uses, swath progress) and how it is (Meteor link, temperature, PrintEngine errors, mute,
 *  watchdog, fire frequency). Built from the live status stream plus the Meteor endpoints. */
export function PrintheadLivePanel({ status }: { status: StatusPayload | null }) {
  const [health, setHealth] = useState<MeteorHealth | null>(null);
  const [safety, setSafety] = useState<MeteorSafety | null>(null);
  const [swaths, setSwaths] = useState<MeteorSwaths | null>(null);
  const [usage, setUsage] = useState<NozzleUsage | null>(null);

  const p = status?.print;
  const running = p?.state === "running" || p?.state === "paused";
  const folder = status?.job?.folder ?? null;
  const cad = p?.print_layer ?? null;

  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    const h = () => api.meteorHealth().then(setHealth).catch(() => setHealth(null));
    const s = () => api.meteorSafety().then(setSafety).catch(() => setSafety(null));
    h(); s();
    const a = setInterval(h, 5000), b = setInterval(s, 3000);
    return () => { clearInterval(a); clearInterval(b); };
  }, [active]);
  useEffect(() => {
    if (!active) return;
    const w = () => api.meteorSwaths().then(setSwaths).catch(() => setSwaths(null));
    w();
    const t = setInterval(w, running ? 1000 : 5000);
    return () => clearInterval(t);
  }, [running, active]);
  useEffect(() => {
    if (!folder) { setUsage(null); return; }
    api.nozzleUsage(folder).then(setUsage).catch(() => setUsage(null));
  }, [folder]);

  const chips = healthChips(health, safety, swaths);
  const band = layerBand(usage, cad);
  const n = usage?.nozzles_per_head ?? 2000;
  const job = headBins(usage?.per_nozzle_layers ?? [], n, BINS);
  const sw = swaths?.swaths ?? [];
  const printedSw = sw.filter((x) => x.state === "printed").length;

  return (
    <div className="mtr-grid">
      <div className="mtr-card">
        <h3>Now printing</h3>
        <div className="kv" style={{ marginTop: 8 }}>
          <span>print</span><span className="v">{p ? `${p.state}${p.macro ? ` (${p.macro})` : ""}` : "—"}</span>
          <span>layer</span><span className="v">{p && p.n_layers ? `${p.layer} of ${p.n_layers}${cad != null ? ` · slice ${cad}` : ""}` : "—"}</span>
          <span>step</span><span className="v">{p?.current_step?.label ?? "—"}</span>
          <span>job</span><span className="v">{status?.job?.name ?? "none selected"}</span>
        </div>
        <div className="mtr-sect">
          <div className="t">Nozzles this layer <span>{band ? (band.used ? `${band.used} nozzles · ${band.first}–${band.last}` : "nothing to print on this layer") : cad == null ? "waiting for a printing layer" : "—"}</span></div>
          <svg viewBox={`0 0 ${BINS} 24`} preserveAspectRatio="none" style={{ width: "100%", height: 36, display: "block" }} role="img" aria-label="nozzles in use on this layer">
            <rect x={0} y={0} width={BINS} height={24} fill="var(--bg-deep)" />
            {job.map((v, i) => v > 0 && <rect key={i} x={i} y={24 - 24 * v} width={1} height={24 * v} fill="var(--line-strong)" />)}
            {band?.first != null && band.last != null && (
              <rect x={((band.first - 1) / n) * BINS} y={0} width={Math.max(0.6, ((band.last - band.first + 1) / n) * BINS)} height={24} fill="var(--accent)" opacity={0.55} />
            )}
            {(usage?.missing ?? []).map((m) => (
              <rect key={`${m.head}:${m.nozzle}`} x={((m.plane_nozzle - 1) / n) * BINS} y={0} width={0.8} height={24}
                fill={band?.dead.some((d) => d.nozzle === m.nozzle && d.head === m.head) ? "var(--err)" : "var(--warn)"} />
            ))}
          </svg>
          <div className="mtr-note">nozzle 1 ← → {n} · orange band = this layer · grey = whole job · red = missing nozzle under the part on this layer</div>
          {band && band.dead.length > 0 && <div className="mtr-note" style={{ color: "var(--err)" }}>
            Missing nozzles under the part on this layer: {band.dead.map((m) => `${m.head}:${m.nozzle}`).join(", ")} (Meteor compensates with neighbours).
          </div>}
        </div>
        <div className="mtr-sect">
          <div className="t">Swaths <span>{swaths?.jobid ? `${printedSw} of ${swaths.swaths_required ?? sw.length} printed · ${swaths.job_state ?? ""}` : "no Meteor job loaded"}</span></div>
          {sw.length > 0 && (
            <div style={{ display: "flex", gap: 3 }}>
              {sw.map((x) => <div key={x.index} title={`swath ${x.index} ${x.state}`} style={{ flex: 1, height: 10, borderRadius: 2,
                background: x.state === "printed" ? "var(--live)" : x.state === "loaded" ? "var(--warn)" : "var(--line)" }} />)}
            </div>
          )}
        </div>
      </div>
      <div className="mtr-card">
        <h3>Head health</h3>
        <div className="kv" style={{ marginTop: 8 }}>
          {chips.flatMap((c) => [
            <span key={`l${c.key}`}>{c.label}</span>,
            <span key={`v${c.key}`} className="v" style={{ color: toneColor[c.tone] }}>{c.value}</span>,
          ])}
        </div>
        <p className="sub" style={{ marginTop: 12 }}>Temperatures, error rules and the watchdog are set in Head health; mutes in Operate › Mute.</p>
      </div>
    </div>
  );
}
