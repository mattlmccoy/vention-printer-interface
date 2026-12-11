import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { diagram, fmtImageX, meteorMatches, placementLine, type PlacementStatus } from "../lib/placement.ts";

const num = (v: string) => (v.trim() === "" ? null : Number(v));
const H3 = { font: "600 12px var(--font-mono)", letterSpacing: ".09em", textTransform: "uppercase", color: "var(--label)" } as const;

/** Print › the selected job: ONE line saying where its part sits in the cylinder and whether
 *  Meteor's Image X is in step (placementLine); the per-job controls (move the part, centre it,
 *  set Image X now, the diagram) open under "change for this job". The one-time calibration lives
 *  in Settings › Calibration › Placement (moved there 2026-12-10). Changes to Meteor ask first. */
export function PlacementCard({ disabled }: { disabled?: boolean }) {
  const [st, setSt] = useState<PlacementStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [partX, setPartX] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [confirmApply, setConfirmApply] = useState(false);

  const load = () => api.placement().then((r) => { setSt(r); setErr(null); }).catch((e: unknown) => setErr(String(e)));
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);
  const run = (p: Promise<PlacementStatus>, ok?: (r: PlacementStatus) => string | null) => {
    setBusy(true); setMsg(null);
    p.then((r) => { setSt(r); setMsg(ok ? ok(r) : null); }).catch((e: unknown) => setMsg(String(e))).finally(() => setBusy(false));
  };

  if (!st) return err ? <div className="mtr-card"><span style={H3}>Placement in the cylinder</span><div className="mtr-empty">{err}</div></div> : null;
  const p = st.plan;
  const g = st.geometry;
  if (!p.job) return null;
  const match = meteorMatches(st);
  const ix = p.image_x;
  const d = p.bbox_x_mm && p.part_x_mm != null ? diagram(p.cylinder_diameter_mm, p.bbox_x_mm, p.bbox_y_mm ?? 0, p.part_x_mm) : null;
  const fitBad = (p.fit_problems?.length ?? 0) > 0;
  const soft = st.trigger.mode === "software";
  const park = st.trigger.mode === "software" ? st.trigger.park_mm : null;
  const calValue = soft ? g.edge_gantry_mm : g.pd_to_edge_mm;
  const line = placementLine(st);

  return (
    <div className="mtr-card">
      <div className="row" style={{ justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <span className="row" style={{ gap: 10 }}><span style={H3}>Placement</span>
          <span className={`plc-line ${line.tone}`} data-testid="placement-line">{line.text}</span></span>
        <label className="row" style={{ gap: 6, fontSize: 13 }} title={calValue == null ? "calibrate first" : undefined}>
          <input type="checkbox" checked={st.auto} disabled={disabled || busy || calValue == null}
            onChange={(e) => run(api.placementSettings({ auto: e.target.checked }))} />
          set Meteor's Image X at print start
        </label>
      </div>

      <details className="plc-change" open={fitBad || undefined}>
        <summary>change for this job</summary>
      <div className="plc-grid">
        {d && (
          <svg viewBox={`0 0 ${d.size} ${d.size}`} width={d.size} height={d.size} role="img"
            aria-label={`part ${p.bbox_x_mm?.toFixed(1)} mm long, its leading edge ${p.part_x_mm?.toFixed(1)} mm inside the cylinder`}>
            <circle cx={d.circle.cx} cy={d.circle.cy} r={d.circle.r} fill="var(--panel-2, transparent)" stroke="var(--line-strong, #888)" strokeWidth={1.5} />
            <rect x={d.part.x} y={d.part.y} width={d.part.w} height={d.part.h} fill={fitBad ? "var(--err-bg)" : "var(--accent)"} fillOpacity={fitBad ? 1 : 0.35}
              stroke={fitBad ? "var(--err)" : "var(--accent)"} strokeWidth={1.5} />
            <line x1={d.edgeX} x2={d.edgeX} y1={d.circle.cy - 18} y2={d.circle.cy + 18} stroke="var(--warn)" strokeWidth={2} />
            <line x1={d.edgeX} x2={d.part.x} y1={d.circle.cy} y2={d.circle.cy} stroke="var(--warn)" strokeDasharray="3 2" />
            <text x={d.size / 2} y={d.size - 2} textAnchor="middle" fontSize={10} fill="var(--muted)">scan →  · leading edge (amber)</text>
          </svg>
        )}
        <div style={{ display: "grid", gap: 10, alignContent: "start" }}>
          <div className="enc-form" style={{ margin: 0 }}>
            <label>Part's leading edge<input inputMode="decimal" disabled={disabled || busy} placeholder={p.part_x_mm?.toFixed(2)} value={partX}
              onChange={(e) => setPartX(e.target.value)} /><span>mm inside the cylinder</span></label>
            <button type="button" className="mtr-btn" disabled={disabled || busy || num(partX) == null}
              onClick={() => { run(api.placementJob(num(partX))); setPartX(""); }}>Set</button>
            <button type="button" className="mtr-btn ghost" disabled={disabled || busy || p.centred}
              onClick={() => run(api.placementJob(null))}>Centre</button>
          </div>
          <div className="mtr-note">
            {p.centred ? "Centred" : "Placed"}: {p.part_x_mm?.toFixed(2)} mm in · page {p.bbox_x_mm?.toFixed(1)} × {p.bbox_y_mm?.toFixed(1)} mm · cylinder Ø{p.cylinder_diameter_mm.toFixed(1)} mm
          </div>
          <div className="mtr-note">Trigger: {soft ? `software PD at the ${park?.toFixed(1)} mm park — counted on the encoder from there, no sensor` : "the PD sensor"} <span className="muted">(Print settings › meteor)</span></div>
          {fitBad && <ul className="enc-problems" style={{ color: "var(--err)" }}>{p.fit_problems!.map((x) => <li key={x}>{x}</li>)}</ul>}
          {(p.warnings?.length ?? 0) > 0 && <ul className="enc-problems">{p.warnings!.map((x) => <li key={x}>{x}</li>)}</ul>}
          <div className="enc-grid" style={{ margin: 0 }}>
            <div className="mtr-stat"><span className="k">Image X for this job</span>
              <span className="v">{fmtImageX(ix?.meteor_mm)}<small>{ix ? `${p.origin_to_edge_mm?.toFixed(2)} (${soft ? "park → edge" : "PD → edge"}) + ${p.part_x_mm?.toFixed(2)} mm${ix.scale_ppm ? ` · encoder ${ix.scale_ppm >= 0 ? "+" : ""}${ix.scale_ppm.toFixed(0)} ppm` : ""}` : p.problems.join("; ")}</small></span></div>
            <div className="mtr-stat"><span className="k">Meteor now</span>
              <span className="v" style={match === false ? { color: "var(--warn)" } : match ? { color: "var(--live)" } : undefined}>
                {st.meteor.x_mm != null ? fmtImageX(st.meteor.x_mm) : "—"}
                <small>{st.meteor.error ?? (match ? "matches this job" : fitBad ? "unchanged — the part doesn't fit (print start is refused)" : match === false ? (st.auto ? "set at print start" : "different — set it, or turn on automatic") : "")}</small></span></div>
          </div>
          {ix && !fitBad && match === false && (!confirmApply ? (
            <div><button type="button" className="mtr-btn" disabled={disabled || busy} onClick={() => setConfirmApply(true)}>Set Meteor's Image X now…</button></div>
          ) : (
            <div className="mtr-confirm">
              Change Meteor's Image X from {fmtImageX(st.meteor.x_mm)} to {fmtImageX(ix.meteor_mm)}?
              <button type="button" className="mtr-btn primary" disabled={busy}
                onClick={() => { setConfirmApply(false); run(api.placementApply(), (r) => r.applied ? `Meteor's Image X is now ${fmtImageX(r.applied.after_mm)}.` : null); }}>Set</button>
              <button type="button" className="mtr-btn ghost" onClick={() => setConfirmApply(false)}>Cancel</button>
            </div>
          ))}
        </div>
      </div>

      </details>
      {calValue == null && <div className="hint" style={{ marginTop: 6 }}>Calibrate it once in <b>Settings › Calibration › Placement in the cylinder</b>; until then the job prints at Meteor's current Image X.</div>}
      {msg && <div className="mtr-result">{msg}</div>}
    </div>
  );
}
