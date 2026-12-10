import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { diagram, fmtImageX, meteorMatches, type GeometryBody, type PlacementStatus } from "../lib/placement.ts";

const num = (v: string) => (v.trim() === "" ? null : Number(v));
const H3 = { font: "600 12px var(--font-mono)", letterSpacing: ".09em", textTransform: "uppercase", color: "var(--label)" } as const;

type Method = "reference" | "test" | "jog" | "manual";

/** Print › the selected job: where its part sits in the build cylinder, and the Image X Meteor
 *  needs for it (PD-to-cylinder-edge distance + part position, scale-corrected by the encoder
 *  calibration). With automatic placement on, print start sets Meteor's Image X and reads it back.
 *  The PD-to-edge distance is measured once in "Calibrate". Changes to Meteor ask first, in-page. */
export function PlacementCard({ disabled }: { disabled?: boolean }) {
  const [st, setSt] = useState<PlacementStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [partX, setPartX] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [confirmApply, setConfirmApply] = useState(false);
  const [openCal, setOpenCal] = useState(false);
  const [method, setMethod] = useState<Method>("reference");
  const [f1, setF1] = useState("");
  const [f2, setF2] = useState("");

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
  const calDerived = soft ? g.edge_derived : g.pd_to_edge_derived;

  const saveGeometry = () => {
    const a = num(f1), b = num(f2);
    let body: GeometryBody | null = null;
    if (method === "manual" && a != null) body = soft ? { method, edge_gantry_mm: a } : { method, pd_to_edge_mm: a };
    if (method === "reference" && a != null) body = { method, measured_part_x_mm: a, ...(b != null ? { image_x_mm: b } : {}) };
    if (method === "test" && a != null && b != null) body = { method, commanded_part_x_mm: a, measured_part_x_mm: b };
    if (method === "jog") body = { method };
    if (!body) { setMsg("fill in the numbers first"); return; }
    run(api.placementGeometry(body), (r) => soft
      ? `Saved: the cylinder edge is at ${r.geometry.edge_gantry_mm?.toFixed(3)} mm on the gantry.`
      : r.geometry.pd_to_edge_mm != null ? `Saved: the PD-to-edge distance is ${r.geometry.pd_to_edge_mm.toFixed(3)} mm.`
        : `Saved the edge at ${r.geometry.edge_gantry_mm?.toFixed(3)} mm; the PD sensor's position is needed for the distance.`);
    setF1(""); setF2("");
  };

  return (
    <div className="mtr-card">
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
        <span style={H3}>Placement in the cylinder</span>
        <label className="row" style={{ gap: 6, fontSize: 13 }} title={calValue == null ? "calibrate first" : undefined}>
          <input type="checkbox" checked={st.auto} disabled={disabled || busy || calValue == null}
            onChange={(e) => run(api.placementSettings({ auto: e.target.checked }))} />
          set Meteor's Image X at print start
        </label>
      </div>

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

      <details className="plc-cal" open={openCal || calValue == null} onToggle={(e) => setOpenCal((e.target as HTMLDetailsElement).open)}>
        <summary>{soft ? "Calibrate: the cylinder edge on the gantry" : "Calibrate: PD sensor to cylinder edge"} {calValue != null ? `· ${calValue.toFixed(3)} mm${calDerived ? " (derived)" : ""}` : "· not measured"}</summary>
        <p className="mtr-note" style={{ margin: "6px 0 10px" }}>
          {soft ? "The gantry position with the nozzle line over the cylinder's leading edge. With a software PD the image is counted from the park, so this is all VPI needs — no sensor."
            : "How far the gantry travels from the moment the product-detect sensor fires until the nozzle line is over the cylinder's leading edge."}
          {" "}Measure it once; every job's Image X follows from it.{g.source ? ` Last set from ${g.source}.` : ""}
          {g.pd_gantry_mm != null ? ` PD sensor fires at ${g.pd_gantry_mm.toFixed(2)} mm on the gantry (${g.pd_gantry_source}).` : " PD sensor position: not measured (Runs › encoder vs gantry › use as PD position)."}
        </p>
        <div className="seg" style={{ marginBottom: 10 }}>
          {(["reference", "test", "jog", "manual"] as Method[]).map((m) => (
            <button key={m} type="button" className={method === m ? "on" : ""} onClick={() => { setMethod(m); setF1(""); setF2(""); }}>
              {m === "reference" ? "From a print" : m === "test" ? "Correct after a test" : m === "jog" ? "Jog to the edge" : "Type it in"}</button>))}
        </div>
        <div className="enc-form">
          {method === "reference" && <>
            <label>Image leading edge landed<input inputMode="decimal" value={f1} onChange={(e) => setF1(e.target.value)} /><span>mm inside the cylinder</span></label>
            <label>with Image X<input inputMode="decimal" placeholder={st.meteor.x_mm?.toFixed(2) ?? ""} value={f2} onChange={(e) => setF2(e.target.value)} /><span>mm (blank = Meteor's now)</span></label>
          </>}
          {method === "test" && <>
            <label>Meant to start<input inputMode="decimal" value={f1} onChange={(e) => setF1(e.target.value)} /><span>mm in</span></label>
            <label>Actually started<input inputMode="decimal" value={f2} onChange={(e) => setF2(e.target.value)} /><span>mm in</span></label>
          </>}
          {method === "manual" && <label>{soft ? "Edge on the gantry" : "PD to edge"}<input inputMode="decimal" value={f1} onChange={(e) => setF1(e.target.value)} /><span>mm</span></label>}
          {method === "jog" && <span className="mtr-note">Jog the printhead until its nozzle line is over the cylinder's leading edge, then save the gantry position{soft ? "." : " (the PD sensor's position turns it into the distance)."}</span>}
          <button type="button" className="mtr-btn primary" disabled={busy} onClick={saveGeometry}>Save</button>
        </div>
        <label className="row" style={{ gap: 6, fontSize: 13, marginTop: 6 }}>
          Cylinder diameter
          <input className="plc-dia" inputMode="decimal" defaultValue={g.cylinder_diameter_mm} onBlur={(e) => {
            const v = num(e.target.value); if (v != null && v !== g.cylinder_diameter_mm) run(api.placementSettings({ cylinder_diameter_mm: v }));
          }} /> mm
        </label>
      </details>
      {msg && <div className="mtr-result">{msg}</div>}
    </div>
  );
}
