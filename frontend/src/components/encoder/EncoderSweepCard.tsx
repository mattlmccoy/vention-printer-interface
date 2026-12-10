import { useEffect, useState } from "react";
import { api } from "../../lib/api.ts";
import { fmtDuration, type SweepStatus } from "../../lib/encoder.ts";
import { EncoderReportBody } from "./EncoderReportCard.tsx";
import { useTabActive } from "../meteor/tabActive.ts";

const num = (v: string) => (v.trim() === "" ? undefined : Number(v));

/** Meteor › Live swaths: the calibration sweep. Drives the printhead gantry back and forth (axis 3
 *  only) with the recoater docked at home, then fits Meteor's encoder against MachineMotion. Every
 *  start needs an in-page confirmation; the operator refuses it unless every check passes. */
export function EncoderSweepCard() {
  const [st, setSt] = useState<SweepStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [speeds, setSpeeds] = useState("");
  const [reps, setReps] = useState("2");
  const [stops, setStops] = useState("8");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const running = st?.sweep?.state === "running" || st?.sweep?.state === "analyzing";
  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    let live = true;
    const load = () => api.encoderSweep()
      .then((r) => { if (live) { setSt(r); setErr(null); } })
      .catch((e: unknown) => { if (live) setErr(String(e)); });
    load();
    const t = setInterval(load, running ? 1000 : 3000);
    return () => { live = false; clearInterval(t); };
  }, [running, active]);

  if (!st) return <div className="mtr-card"><h3>Calibrate encoder vs gantry</h3><div className="mtr-empty">{err ?? "Reading…"}</div></div>;
  const d = st.defaults;
  const sw = st.sweep;
  const body = {
    from_mm: num(from), to_mm: num(to), reps: num(reps), stops: num(stops),
    speeds: speeds.trim() ? speeds.split(/[,\s]+/).filter(Boolean).map(Number) : undefined,
  };
  const shown = {
    from: body.from_mm ?? d.from_mm, to: body.to_mm ?? d.to_mm,
    speeds: body.speeds ?? d.speeds, reps: body.reps ?? d.reps, stops: body.stops ?? d.stops,
  };
  const ready = st.problems.length === 0 && !running;

  const start = () => {
    setBusy(true); setMsg(null);
    api.encoderSweepStart(body)
      .then(() => { setConfirm(false); return api.encoderSweep().then(setSt); })
      .catch((e: unknown) => setMsg(String(e)))
      .finally(() => setBusy(false));
  };
  const cancel = () => {
    api.encoderSweepCancel().then(() => api.encoderSweep().then(setSt)).catch((e: unknown) => setMsg(String(e)));
  };

  return (
    <div className="mtr-card">
      <h3>Calibrate encoder vs gantry</h3>
      <p className="sub">
        Moves the printhead gantry back and forth between two points at a few speeds, with stops on the way, while Meteor's encoder and
        MachineMotion both watch. Only axis 3 moves. The recoater has to be docked at home (0–{(st.dock_mm + st.dock_tol_mm).toFixed(0)} mm)
        and is checked again before every move.
      </p>

      {running && sw ? (
        <div>
          <div className="mtr-progress"><i style={{ width: `${(100 * sw.progress.done) / Math.max(1, sw.progress.total)}%` }} /></div>
          <p className="enc-note" style={{ marginTop: 8 }}>
            {sw.state === "analyzing" ? "Fitting the encoder to the gantry…"
              : `Move ${sw.progress.done + 1} of ${sw.progress.total}${sw.leg ? `: ${sw.leg.kind} to ${sw.leg.target_mm.toFixed(0)} mm at ${sw.leg.speed.toFixed(0)} mm/s` : ""}`}
            {sw.started_at ? ` · ${fmtDuration(Date.now() / 1000 - sw.started_at)} of about ${fmtDuration(sw.est_s)}` : ""}
          </p>
          <div className="mtr-btns">
            <button type="button" className="mtr-btn danger" onClick={cancel}>Cancel sweep</button>
            <span className="muted" style={{ fontSize: 13 }}>Stops after the current move. For an immediate stop use STOP / E-STOP.</span>
          </div>
        </div>
      ) : (
        <>
          <div className="enc-form">
            <label>From<input inputMode="decimal" placeholder={d.from_mm?.toFixed(0)} value={from} onChange={(e) => setFrom(e.target.value)} /><span>mm</span></label>
            <label>To<input inputMode="decimal" placeholder={d.to_mm?.toFixed(0)} value={to} onChange={(e) => setTo(e.target.value)} /><span>mm</span></label>
            <label>Speeds<input placeholder={d.speeds?.join(", ")} value={speeds} onChange={(e) => setSpeeds(e.target.value)} /><span>mm/s</span></label>
            <label>Passes each<input inputMode="numeric" value={reps} onChange={(e) => setReps(e.target.value)} /><span>× there and back</span></label>
            <label>Stops<input inputMode="numeric" value={stops} onChange={(e) => setStops(e.target.value)} /><span>each way</span></label>
          </div>
          {d.error && <p className="enc-note" style={{ color: "var(--err)" }}>{d.error}</p>}
          {st.problems.length > 0 ? (
            <ul className="enc-problems">{st.problems.map((p) => <li key={p}>{p}</li>)}</ul>
          ) : <p className="enc-note" style={{ color: "var(--live)" }}>Ready: armed, both gantries referenced, recoater docked, encoder reading.</p>}
          <div className="mtr-btns">
            {!confirm ? (
              <button type="button" className="mtr-btn primary" disabled={!ready || busy} onClick={() => { setConfirm(true); setMsg(null); }}>Run calibration sweep…</button>
            ) : (
              <div className="mtr-confirm">
                Move the printhead gantry between {shown.from} and {shown.to} mm at {shown.speeds.join(" and ")} mm/s,
                {" "}{shown.reps}× each, then {shown.stops} stops each way (about {fmtDuration(d.est_s)} at the defaults)?
                <button type="button" className="mtr-btn primary" disabled={busy || !ready} onClick={start}>{busy ? "Starting…" : "Start"}</button>
                <button type="button" className="mtr-btn ghost" disabled={busy} onClick={() => setConfirm(false)}>Cancel</button>
              </div>
            )}
          </div>
        </>
      )}
      {msg && <div className="mtr-result">{msg}</div>}

      {sw && !running && sw.state !== "idle" && (
        <div style={{ marginTop: 16, borderTop: "1px solid var(--line)", paddingTop: 12 }}>
          <div className="hint" style={{ textTransform: "none", letterSpacing: 0, marginBottom: 8 }}>
            Last sweep: {sw.state === "done" ? `finished${sw.saved ? ` (saved as ${sw.saved})` : ""}` : sw.state === "cancelled" ? "cancelled" : `stopped — ${sw.error}`}
            {sw.started_at && sw.ended_at ? ` · ${fmtDuration(sw.ended_at - sw.started_at)}` : ""}
          </div>
          {sw.state === "done" && sw.result && (
            <EncoderReportBody report={sw.result} what="sweep" save={() => api.encoderCalibrate({ source: "sweep" })} />
          )}
        </div>
      )}
    </div>
  );
}
