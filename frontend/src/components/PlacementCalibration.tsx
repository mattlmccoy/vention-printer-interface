import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import type { GeometryBody, PlacementStatus } from "../lib/placement.ts";
import type { StatusPayload } from "../lib/telemetry.ts";
import type { Call } from "./views/types.ts";

const num = (v: string) => (v.trim() === "" ? null : Number(v));
const PRINTHEAD = 3;

/** Settings › Calibration › Placement in the cylinder — the ONE-TIME calibration that lets the
 *  console centre every job in the cylinder by itself (moved here from the Print page, 2026-12-10).
 *  Plain steps: jog the nozzle line over the cylinder's front edge and save it; optionally check on
 *  paper and correct. The other ways (correct after a test, type the number in) stay under "Other
 *  ways". Saving goes through the same POST /api/placement/geometry as before. */
export function PlacementCalibration({ status, gates, call }: { status: StatusPayload | null; gates: Gates; call: Call }) {
  const [st, setSt] = useState<PlacementStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [landed, setLanded] = useState("");
  const [withX, setWithX] = useState("");
  const [other, setOther] = useState<"test" | "manual">("test");
  const [f1, setF1] = useState("");
  const [f2, setF2] = useState("");

  const load = () => api.placement().then((r) => { setSt(r); setErr(null); }).catch((e: unknown) => setErr(String(e)));
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);
  const save = (body: GeometryBody, soft: boolean) => {
    setBusy(true); setMsg(null);
    api.placementGeometry(body).then((r) => {
      setSt(r);
      setMsg(soft ? `Saved: the cylinder's front edge is at ${r.geometry.edge_gantry_mm?.toFixed(2)} mm on the gantry.`
        : r.geometry.pd_to_edge_mm != null ? `Saved: ${r.geometry.pd_to_edge_mm.toFixed(2)} mm from the sensor to the edge.`
          : `Saved the edge at ${r.geometry.edge_gantry_mm?.toFixed(2)} mm. Still needed: where the product-detect sensor fires (see below).`);
    }).catch((e: unknown) => setMsg(String(e))).finally(() => setBusy(false));
  };

  if (!st) return <div className="body"><div className="hint">{err ?? "…"}</div></div>;
  const g = st.geometry;
  const soft = st.trigger.mode === "software";
  const cal = soft ? g.edge_gantry_mm : g.pd_to_edge_mm;
  const ok = gates.controllable && !gates.printActive;
  const pos = status?.controller?.telemetry?.positions?.[String(PRINTHEAD)];
  const jog = (mm: number) => call(`jog printhead ${mm > 0 ? "+" : ""}${mm} mm`, () => api.move(PRINTHEAD, "rel", mm));

  return (
    <div className="body plc-calib">
      <p className="sub">
        The console centres every job in the cylinder by itself. For that it needs <b>one</b> number:{" "}
        {soft ? "where the cylinder's front edge is on the printhead gantry (the image is counted from the software-PD park)."
          : "how far the printhead travels after the product-detect sensor fires before the nozzles reach the cylinder's front edge."}{" "}
        Measure it once here.
      </p>
      <div className={`plc-now ${cal == null ? "warn" : "ok"}`}>
        {cal == null ? "Not calibrated yet." : soft ? `Calibrated: front edge at ${cal.toFixed(2)} mm on the gantry` : `Calibrated: ${cal.toFixed(2)} mm from the sensor to the edge`}
        {g.source ? <span className="hint"> · last set from {g.source}</span> : null}
      </div>

      <ol className="plc-steps">
        <li>
          <b>Jog the printhead until the nozzle line sits right over the cylinder's front edge.</b>
          <div className="row">
            <button className="small" disabled={!ok} onClick={() => jog(-10)}>◀ 10 mm</button>
            <button className="small" disabled={!ok} onClick={() => jog(-1)}>◀ 1 mm</button>
            <button className="small" disabled={!ok} onClick={() => jog(1)}>1 mm ▶</button>
            <button className="small" disabled={!ok} onClick={() => jog(10)}>10 mm ▶</button>
            <span className="hint">printhead at {typeof pos === "number" ? `${pos.toFixed(2)} mm` : "—"}</span>
          </div>
          {!ok && <div className="lock">{gates.printActive ? "a print is running" : "take control (ARM) to jog"}</div>}
        </li>
        <li>
          <b>Press "That's the edge".</b>{" "}
          {soft ? "That position is saved." : "The console subtracts where the sensor fires and saves the distance."}
          <div className="row"><button className="cta primary" disabled={busy || typeof pos !== "number"} onClick={() => save({ method: "jog" }, soft)}>That's the edge</button></div>
          {!soft && g.pd_gantry_mm == null && (
            <div className="hint">Also needed once: where the product-detect sensor fires on the gantry (Runs › encoder vs gantry › use as PD position).</div>
          )}
        </li>
        <li>
          <b>Check it on paper</b> (optional): print a test, measure how far inside the cylinder the image's front edge landed, and correct.
          <div className="row">
            <span className="hint">landed</span>
            <input inputMode="decimal" value={landed} onChange={(e) => setLanded(e.target.value)} style={{ width: 80 }} />
            <span className="hint">mm inside the cylinder, with Image X</span>
            <input inputMode="decimal" placeholder={st.meteor.x_mm?.toFixed(2) ?? ""} value={withX} onChange={(e) => setWithX(e.target.value)} style={{ width: 90 }} />
            <span className="hint">mm (blank = Meteor's now)</span>
            <button className="small" disabled={busy || num(landed) == null}
              onClick={() => { const b = num(withX); save({ method: "reference", measured_part_x_mm: num(landed)!, ...(b != null ? { image_x_mm: b } : {}) }, soft); setLanded(""); setWithX(""); }}>Correct</button>
          </div>
        </li>
      </ol>

      <details className="plc-other">
        <summary>Other ways</summary>
        <div className="seg" style={{ margin: "8px 0" }}>
          <button className={other === "test" ? "on" : ""} onClick={() => { setOther("test"); setF1(""); setF2(""); }}>Correct after a test</button>
          <button className={other === "manual" ? "on" : ""} onClick={() => { setOther("manual"); setF1(""); setF2(""); }}>Type it in</button>
        </div>
        <div className="row">
          {other === "test" ? <>
            <span className="hint">meant to start</span><input inputMode="decimal" value={f1} onChange={(e) => setF1(e.target.value)} style={{ width: 80 }} />
            <span className="hint">mm in, actually started</span><input inputMode="decimal" value={f2} onChange={(e) => setF2(e.target.value)} style={{ width: 80 }} />
            <span className="hint">mm in</span>
            <button className="small" disabled={busy || num(f1) == null || num(f2) == null}
              onClick={() => save({ method: "test", commanded_part_x_mm: num(f1)!, measured_part_x_mm: num(f2)! }, soft)}>Save</button>
          </> : <>
            <span className="hint">{soft ? "front edge on the gantry" : "sensor to edge"}</span><input inputMode="decimal" value={f1} onChange={(e) => setF1(e.target.value)} style={{ width: 90 }} />
            <span className="hint">mm</span>
            <button className="small" disabled={busy || num(f1) == null}
              onClick={() => save(soft ? { method: "manual", edge_gantry_mm: num(f1)! } : { method: "manual", pd_to_edge_mm: num(f1)! }, soft)}>Save</button>
          </>}
        </div>
      </details>

      <label className="row" style={{ marginTop: 12 }}>
        <span className="hint">Cylinder diameter</span>
        <input inputMode="decimal" defaultValue={g.cylinder_diameter_mm} style={{ width: 80 }} onBlur={(e) => {
          const v = num(e.target.value);
          if (v != null && v !== g.cylinder_diameter_mm) api.placementSettings({ cylinder_diameter_mm: v }).then(setSt).catch((x: unknown) => setMsg(String(x)));
        }} />
        <span className="hint">mm</span>
      </label>
      {msg && <div className="mtr-result">{msg}</div>}
    </div>
  );
}
