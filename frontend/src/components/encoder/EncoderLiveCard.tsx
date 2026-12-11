import { useEffect, useState } from "react";
import { api } from "../../lib/api.ts";
import { agreementLevel, fmtAccel, fmtMm, fmtMs, fmtPpm, fmtSpeed, type EncoderLive } from "../../lib/encoder.ts";
import { EncoderChart } from "./EncoderChart.tsx";
import { useTabActive } from "../meteor/tabActive.ts";

const LVL = { ok: "var(--live)", warn: "var(--warn)", err: "var(--err)" } as const;

/** Meteor › Printing: the encoder now, the gantry beside it, and how far apart they are.
 *  Polled once a second while the tab is open; reads only. */
export function EncoderLiveCard({ data, err: errIn }: { data?: EncoderLive | null; err?: string | null } = {}) {
  const [own, setD] = useState<EncoderLive | null>(null);
  const [ownErr, setErr] = useState<string | null>(null);
  // A parent that already polls the encoder (Meteor › Printing) passes it in; then this card doesn't poll.
  const fed = data !== undefined;
  const d = fed ? data : own;
  const err = fed ? (errIn ?? null) : ownErr;
  const active = useTabActive();
  useEffect(() => {
    if (!active || fed) return;  // hidden Meteor tab, or fed by the parent: don't poll
    let live = true;
    const load = () => api.meteorEncoder()
      .then((r) => { if (live) { setD(r); setErr(null); } })
      .catch((e: unknown) => { if (live) setErr(String(e)); });
    load();
    const t = setInterval(load, 1000);
    return () => { live = false; clearInterval(t); };
  }, [active, fed]);

  if (!d) return <div className="mtr-card"><h3>Encoder vs gantry</h3><div className="mtr-empty">{err ?? "Reading…"}</div></div>;
  if (d.state === "off") return <div className="mtr-card"><h3>Encoder vs gantry</h3><div className="mtr-empty">{d.error}</div></div>;
  const e = d.encoder, g = d.gantry, fit = d.fit;
  const stateText = d.state === "waiting" ? "waiting for the operator to connect to Meteor"
    : d.state === "error" ? `Meteor read failed: ${d.error}` : d.state === "sampling"
      ? `${d.rate_hz ? `${d.rate_hz.toFixed(0)} Hz` : "sampling"}${d.update_dt_s ? ` · Meteor refreshes every ${(d.update_dt_s * 1000).toFixed(0)} ms` : ""}` : d.state;
  const h = d.history;
  return (
    <div className="mtr-card">
      <h3>Encoder vs gantry</h3>
      <p className="sub">Meteor's encoder (the print clock) next to MachineMotion's printhead gantry (axis 3). {stateText}.</p>
      <div className="enc-grid">
        <div className="mtr-stat"><span className="k">Encoder</span>
          <span className="v">{e ? (e.pos_mm != null ? fmtMm(e.pos_mm, 2) : `${Math.round(e.x_px).toLocaleString()} px`) : "—"}
            <small>{e ? `${Math.round(e.x_px).toLocaleString()} px${e.epochs > 1 ? ` · re-zeroed ${e.epochs - 1}×` : ""}` : ""}</small></span></div>
        <div className="mtr-stat"><span className="k">Gantry</span>
          <span className="v">{g ? fmtMm(g.pos_mm, 2) : "—"}<small>{g ? `reported ${g.age_s < 2 ? "now" : `${g.age_s.toFixed(0)} s ago`}` : "not connected / not referenced"}</small></span></div>
        <div className="mtr-stat"><span className="k">Drift</span>
          <span className="v" style={fit ? { color: LVL[agreementLevel(Math.abs(fit.drift_mm))] } : undefined}>{fit ? fmtMm(fit.drift_mm, 3) : "—"}
            <small>{fit ? `rms ${fmtMm(fit.rms_mm, 3)} over ${fit.window_s.toFixed(0)} s` : "not lined up yet"}</small></span></div>
        <div className="mtr-stat"><span className="k">Speed</span>
          <span className="v">{fmtSpeed(e?.speed_mm_s)}<small>gantry {fmtSpeed(g?.speed_mm_s)}</small></span></div>
        <div className="mtr-stat"><span className="k">Acceleration</span>
          <span className="v">{fmtAccel(e?.accel_mm_s2)}<small>{e?.smoothing_s ? `smoothed over ${(e.smoothing_s * 1000).toFixed(0)} ms` : "encoder"}</small></span></div>
        <div className="mtr-stat"><span className="k">Fire frequency</span>
          <span className="v">{e?.freq_hz != null ? `${(e.freq_hz / 1000).toFixed(2)} kHz` : "—"}<small>= {fmtSpeed(e?.fire_speed_mm_s)} · 1 s avg</small></span></div>
        <div className="mtr-stat"><span className="k">Scale · lag</span>
          <span className="v">{fit ? fmtPpm(fit.scale_ppm) : "—"}<small>{fit ? `${fit.scale_fitted ? "fitted" : "saved"} · lag ${fmtMs(fit.lag_ms)}` : d.frame ?? ""}</small></span></div>
      </div>
      {!fit && d.fit_reason && <p className="enc-note">Drift: {d.fit_reason}.</p>}
      {h && h.encoder.length > 1 && (
        <div className="enc-charts">
          <EncoderChart xLabel="s" yUnit="mm/s" height={130} series={[
            { label: "encoder speed", color: "var(--accent)", points: h.encoder.map((p) => ({ x: p.t, y: p.v })) },
            { label: "gantry speed", color: "var(--live)", points: h.gantry.map((p) => ({ x: p.t, y: p.v })), dots: true },
          ]} />
          {h.residual.length > 1 && <EncoderChart xLabel="s" yUnit="mm" height={110} minHalf={0.1} band={0.1} series={[
            { label: "gantry − encoder", color: "var(--fg)", points: h.residual.map((p) => ({ x: p.t, y: p.mm })), dots: true },
          ]} />}
        </div>
      )}
      <p className="sub" style={{ marginTop: 10 }}>
        {d.calibration ? `Calibrated ${new Date(d.calibration.saved_at * 1000).toLocaleDateString()} from ${d.calibration.source} (${fmtPpm(d.calibration.scale_ppm)}).`
          : "Not calibrated: positions line up from the last minute of motion. Save a calibration from a run in Runs › Encoder vs gantry."}
      </p>
    </div>
  );
}
