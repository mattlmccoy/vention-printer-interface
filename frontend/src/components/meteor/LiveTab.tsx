import { useEffect, useState, type ReactNode } from "react";
import { api, type MeteorHealth, type MeteorSafety, type MeteorSwaths } from "../../lib/api.ts";
import type { EncoderLive } from "../../lib/encoder.ts";
import { liveFigures } from "../../lib/meteor_figures.ts";
import { swathProgress } from "../../lib/meteorHealth.ts";
import { headBins, type NozzleUsage } from "../../lib/nozzle_coverage.ts";
import { healthChips, layerBand } from "../../lib/printhead_live.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { EncoderLiveCard } from "../encoder/EncoderLiveCard.tsx";
import { Board } from "../Board.tsx";
import type { EditPageState } from "../EditPage.tsx";
import { KeyFigures } from "./KeyFigures.tsx";
import { useTabActive } from "./tabActive.ts";

const BINS = 200;
const toneColor = { ok: "var(--live)", warn: "var(--warn)", err: "var(--err)", "": undefined } as const;
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const px = (v: number | null) => (v == null ? "—" : Math.round(v).toLocaleString());

/** Meteor › Printing: what the head is printing now and how it is — the former "Printhead live" and
 *  "Live swaths" tabs on one page; `children` (the job queue) go in the side column above the events. Each source is read once here and shared by the cards (the two
 *  tabs used to poll swaths separately). Reads only; nothing here changes the machine. */
export function LiveTab({ status, children, ep }: { status: StatusPayload | null; children?: ReactNode; ep: EditPageState }) {
  const [health, setHealth] = useState<MeteorHealth | null>(null);
  const [safety, setSafety] = useState<MeteorSafety | null>(null);
  const [swaths, setSwaths] = useState<MeteorSwaths | null>(null);
  const [swErr, setSwErr] = useState<string | null>(null);
  const [enc, setEnc] = useState<EncoderLive | null>(null);
  const [encErr, setEncErr] = useState<string | null>(null);
  const [usage, setUsage] = useState<NozzleUsage | null>(null);

  const p = status?.print ?? null;
  const folder = status?.job?.folder ?? null;
  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    let live = true;
    const h = () => api.meteorHealth().then((r) => { if (live) setHealth(r); }).catch(() => { if (live) setHealth(null); });
    const s = () => api.meteorSafety().then((r) => { if (live) setSafety(r); }).catch(() => { if (live) setSafety(null); });
    const w = () => api.meteorSwaths().then((r) => { if (live) { setSwaths(r); setSwErr(null); } })
      .catch((e: unknown) => { if (live) setSwErr(String(e)); });
    const e = () => api.meteorEncoder().then((r) => { if (live) { setEnc(r); setEncErr(null); } })
      .catch((x: unknown) => { if (live) setEncErr(String(x)); });
    h(); s(); w(); e();
    const t = [setInterval(h, 5000), setInterval(s, 3000), setInterval(w, 1000), setInterval(e, 1000)];
    return () => { live = false; t.forEach(clearInterval); };
  }, [active]);
  useEffect(() => {
    if (!folder) { setUsage(null); return; }
    api.nozzleUsage(folder).then(setUsage).catch(() => setUsage(null));
  }, [folder]);

  return (
    <>
      <KeyFigures figs={liveFigures({ print: p, swaths, encoder: enc })} />
      {/* balanced default (2026-12-11): ~850 px a side, was 475 vs 1,224 */}
      <Board key={ep.epoch} page="meteor-printing" editing={ep.editing}
        defaults={[["now", "swaths", "queue", "events"], ["encoder", "health"]]}
        items={{
          now: <NowPrintingCard status={status} swaths={swaths} usage={usage} />,
          swaths: <SwathsCard d={swaths} err={swErr} />,
          queue: children ?? null,
          events: <JobEventsCard d={swaths} />,
          encoder: <EncoderLiveCard data={enc} err={encErr} />,
          health: <HeadHealthCard health={health} safety={safety} swaths={swaths} />,
        }} />
    </>
  );
}

function NowPrintingCard({ status, swaths, usage }: { status: StatusPayload | null; swaths: MeteorSwaths | null; usage: NozzleUsage | null }) {
  const p = status?.print;
  const cad = p?.print_layer ?? null;
  const band = layerBand(usage, cad);
  const n = usage?.nozzles_per_head ?? 2000;
  const job = headBins(usage?.per_nozzle_layers ?? [], n, BINS);
  const sw = swaths?.swaths ?? [];
  const printedSw = sw.filter((x) => x.state === "printed").length;
  return (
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
  );
}

function SwathsCard({ d, err }: { d: MeteorSwaths | null; err: string | null }) {
  if (!d) return <div className="mtr-card"><h3>Swaths this layer</h3><div className="mtr-empty">{err ?? "Reading Meteor…"}</div></div>;
  const prog = swathProgress(d.swaths, d.swaths_required);
  return (
    <div className="mtr-card">
      <h3>Swaths this layer</h3>
      <p className="sub">Top view, in print order. A swath is loaded once Meteor has sent it to the hardware.{err ? ` Meteor not answering: ${err}` : ""}</p>
      {d.swaths.length === 0 ? (
        <div className="mtr-empty">
          {d.jobid ? `Meteor lists no swaths for ${d.jobid}${d.swath_result && d.swath_result !== "Success" ? ` (${d.swath_result})` : ""}.`
            : "No job in Meteor. Swaths show up here when a layer is queued."}
        </div>
      ) : (
        <>
          <div className="mtr-progress"><i style={{ width: `${prog.pct}%` }} /></div>
          <div className="mtr-swaths" style={{ marginTop: 14 }}>
            {d.swaths.map((s) => (
              <div key={s.index} className={`sw ${s.state}`}>
                <span className="lbl">S{s.index} {s.reverse ? "←" : "→"}</span>
                <span className="band" title={`${s.state} · Y ${px(s.y_px)} px`}><i /></span>
              </div>
            ))}
          </div>
          <div className="mtr-legend"><span><i className="printed" />printed</span><span><i className="loaded" />loaded, printing</span><span><i className="waiting" />not loaded</span></div>
          <details style={{ marginTop: 14 }}>
            <summary>Swath details</summary>
            <table className="mtr-table" style={{ marginTop: 10 }}>
              <thead><tr><th>Swath</th><th>Dir</th><th>Y px</th><th>Start px</th><th>Length px</th><th>State</th></tr></thead>
              <tbody>
                {d.swaths.map((s) => (
                  <tr key={s.index} style={{ color: s.state === "loaded" ? "var(--warn)" : undefined }}>
                    <td className="num">{s.index}</td><td>{s.reverse ? "←" : "→"}</td>
                    <td className="num">{px(s.y_px)}</td><td className="num">{px(s.start_px)}</td><td className="num">{px(s.length_px)}</td>
                    <td style={{ color: s.state === "printed" ? "var(--accent)" : s.state === "loaded" ? "var(--warn)" : "var(--muted)" }}>{s.state === "loaded" ? "printing" : s.state}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </div>
  );
}

function HeadHealthCard({ health, safety, swaths }: { health: MeteorHealth | null; safety: MeteorSafety | null; swaths: MeteorSwaths | null }) {
  const chips = healthChips(health, safety, swaths);
  return (
    <div className="mtr-card">
      <h3>Head health</h3>
      <div className="kv" style={{ marginTop: 8 }}>
        {chips.flatMap((c) => [
          <span key={`l${c.key}`}>{c.label}</span>,
          <span key={`v${c.key}`} className="v" style={{ color: toneColor[c.tone] }}>{c.value}</span>,
        ])}
      </div>
      <p className="sub" style={{ marginTop: 12 }}>Temperatures, error rules and the watchdog are set in Heads; mutes in Nozzles › Mute.</p>
    </div>
  );
}

function JobEventsCard({ d }: { d: MeteorSwaths | null }) {
  const events = d?.events ?? [];
  return (
    <div className="mtr-card">
      <h3>Job events</h3>
      <p className="sub">Pushed by Meteor as jobs start, finish or abort.</p>
      {events.length === 0 ? <div className="mtr-empty">None since this operator connected.</div> : (
        <div className="mtr-log">
          {events.slice(0, 12).flatMap((e, i) => [
            <span key={`t${i}`}>{clock(e.t)}</span>, <b key={`s${i}`}>{e.state}</b>, <span key={`j${i}`}>{e.jobid}</span>,
          ])}
        </div>
      )}
    </div>
  );
}
