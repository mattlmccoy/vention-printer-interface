import { useEffect, useState } from "react";
import { api } from "../../lib/api.ts";
import {
  agreementLevel, fmtAccel, fmtMm, fmtMs, fmtPpm, fmtSpeed, scaleSentence, statusText, type EncoderCalibration, type EncoderReport,
} from "../../lib/encoder.ts";
import { EncoderChart } from "./EncoderChart.tsx";

const LVL = { ok: "var(--live)", warn: "var(--warn)", err: "var(--err)" } as const;

/** Runs › one run: Meteor's encoder against what MachineMotion reported for the printhead gantry.
 *  Reads the run's files; "Use as calibration" saves VPI's own record (after an in-page confirm) and
 *  touches neither Meteor's cfg nor MachineMotion. */
export function EncoderReportCard({ run }: { run: string }) {
  const [r, setR] = useState<EncoderReport | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setR(null); setErr(null);
    api.analysisEncoder(run).then((x) => { if (live) setR(x); }).catch((e: unknown) => { if (live) setErr(String(e)); });
    return () => { live = false; };
  }, [run]);

  const head = <h3>encoder vs gantry <span className="hint" style={{ textTransform: "none", letterSpacing: 0, fontWeight: 400 }}>Meteor's print clock vs MachineMotion axis 3</span></h3>;
  if (err) return <div className="card">{head}<div className="chart-empty">{err}</div></div>;
  if (!r) return <div className="card">{head}<div className="chart-empty">reading…</div></div>;
  return (
    <div className="card">
      {head}
      <EncoderReportBody report={r} what="run" save={() => api.encoderCalibrate({ source: "run", run })}
        reload={() => api.analysisEncoder(run).then(setR)} />
    </div>
  );
}

/** The report itself, for a run or a calibration sweep. `save` stores it as the calibration. */
export function EncoderReportBody({ report: r, what, save: doSave, reload }: {
  report: EncoderReport; what: "run" | "sweep";
  save: () => Promise<{ calibration: EncoderCalibration }>; reload?: () => Promise<unknown>;
}) {
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [showPasses, setShowPasses] = useState(false);
  const [savedCal, setSavedCal] = useState<EncoderCalibration | null>(null);

  const save = () => {
    setBusy(true);
    doSave()
      .then((x) => {
        setMsg(`Saved: ${fmtPpm(x.calibration.scale_ppm)}, lag ${fmtMs(x.calibration.lag_ms)}. The live view now uses it.`);
        setConfirm(false); setSavedCal(x.calibration);
        return reload?.();
      })
      .catch((e: unknown) => setMsg(String(e)))
      .finally(() => setBusy(false));
  };

  if (r.status !== "ok" || !r.summary) return <div className="chart-empty">{statusText(r.status)}</div>;
  const s = r.summary;
  const cal = savedCal ?? r.calibration;
  const lvl = agreementLevel(s.rms_mm);
  const passes = r.passes ?? [];
  const bins = r.error_by_position ?? [];
  return (
    <>
      <p className="enc-lede">
        <b style={{ color: LVL[lvl] }}>{lvl === "ok" ? "They agree" : lvl === "warn" ? "They mostly agree" : "They disagree"}</b>{" "}
        to {fmtMm(s.rms_mm, 3)} rms (95 % within {fmtMm(s.p95_mm, 2)}) once lined up. {scaleSentence(s)}
      </p>
      <div className="enc-grid">
        <div className="mtr-stat"><span className="k">Scale</span><span className="v">{fmtPpm(s.scale_ppm)}<small>{s.scale_fitted ? `± ${(s.scale_se_ppm ?? 0).toFixed(0)} ppm · ${(Math.abs(s.mm_per_px) * 1000).toFixed(4)} µm/px` : "nominal (too little travel)"}</small></span></div>
        <div className="mtr-stat"><span className="k">Time lag</span><span className="v">{fmtMs(s.lag_ms)}<small>{s.lag_fitted ? "gantry report behind encoder" : "not measured (no motion)"}</small></span></div>
        <div className="mtr-stat"><span className="k">Backlash</span>
          <span className="v" style={s.backlash_mm != null && !s.backlash_significant ? { color: "var(--muted)" } : undefined}>
            {s.backlash_mm == null ? "—" : s.backlash_significant ? fmtMm(s.backlash_mm, 2) : "none measurable"}
            <small>{s.backlash_mm == null ? "needs stops both ways"
              : `${fmtMm(s.backlash_mm, 2)}${s.backlash_se_mm != null ? ` ± ${s.backlash_se_mm.toFixed(2)}` : ""} · ${s.backlash_method ?? ""} · 0.1 mm readout`}</small></span></div>
        <div className="mtr-stat"><span className="k">Speed</span><span className="v">{fmtSpeed(s.peak_speed_mm_s)}<small>peak · gantry off by {fmtSpeed(s.speed_rms_mm_s)} rms</small></span></div>
        <div className="mtr-stat"><span className="k">Acceleration</span><span className="v">{fmtAccel(s.peak_accel_mm_s2)}<small>peak, encoder{s.smoothing_s ? ` · ${(s.smoothing_s * 1000).toFixed(0)} ms smoothing` : ""}</small></span></div>
        <div className="mtr-stat"><span className="k">Samples</span><span className="v">{s.pairs.toLocaleString()}<small>{r.encoder_samples.toLocaleString()} encoder · {(r.epochs ?? 1) > 1 ? `re-zeroed ${(r.epochs ?? 1) - 1}×` : "one zero"}{r.update_dt_s ? ` · refresh ${(r.update_dt_s * 1000).toFixed(0)} ms` : ""}</small></span></div>
      </div>

      <div className="hint enc-sec">disagreement along the axis — gantry minus encoder, per 10 mm, after lining up</div>
      <EncoderChart xLabel="mm (gantry)" yUnit="mm" minHalf={0.1} band={0.1} series={[
        { label: "after moving +", color: "var(--accent)", points: bins.map((b) => ({ x: b.pos_mm, y: b.fwd_mm ?? NaN })) },
        { label: "after moving −", color: "var(--live)", points: bins.map((b) => ({ x: b.pos_mm, y: b.back_mm ?? NaN })) },
      ]} />

      <div className="hint enc-sec">speed over the run — encoder (line) and gantry report (dots)</div>
      <EncoderChart xLabel="s" yUnit="mm/s" series={[
        { label: "encoder", color: "var(--accent)", points: (r.encoder_series ?? []).map((p) => ({ x: p.t, y: p.v })) },
        { label: "gantry", color: "var(--live)", points: (r.gantry_speed_series ?? []).map((p) => ({ x: p.t, y: p.v })), dots: true },
      ]} />

      <div className="hint enc-sec">acceleration — encoder</div>
      <EncoderChart xLabel="s" yUnit="mm/s²" height={120} series={[
        { label: "encoder", color: "var(--fg)", points: (r.encoder_series ?? []).map((p) => ({ x: p.t, y: p.a })) },
      ]} />

      {r.fire_frequency && (
        <p className="sub enc-sec" style={{ textTransform: "none", letterSpacing: 0 }}>
          Fire frequency vs encoder speed: {(r.fire_frequency.ratio_median * 100).toFixed(2)} %
          {Math.abs(r.fire_frequency.ratio_median - 1) < 0.005 ? " — Meteor's pixel clock matches its own encoder count." : " — Meteor's pixel clock and encoder count disagree: check the [Encoder] settings."}
        </p>
      )}

      {r.pd?.forward && (
        <div className="sub enc-sec" style={{ textTransform: "none", letterSpacing: 0 }}>
          Product detect fired at <b>{r.pd.forward.position_mm.toFixed(2)} mm</b> on the gantry
          {r.pd.forward.uncertainty_mm != null ? ` ± ${r.pd.forward.uncertainty_mm.toFixed(3)} mm` : ""} ({r.pd.forward.n} detects
          {r.pd.forward.method === "overlap" ? ", all consistent" : ` — not all consistent, by ${r.pd.forward.inconsistent_by_mm?.toFixed(2)} mm: the sensor may have moved`}).
          {what === "run" && r.run && (
            <button type="button" className="cta sm" style={{ marginLeft: 10 }} disabled={busy}
              onClick={() => { setBusy(true); api.placementPd(r.run).then(() => setMsg("Saved as the PD sensor position for placement.")).catch((e: unknown) => setMsg(String(e))).finally(() => setBusy(false)); }}>
              Use as the PD position</button>
          )}
        </div>
      )}

      {passes.length > 0 && (
        <>
          <button type="button" className="cta sm" style={{ marginTop: 10 }} onClick={() => setShowPasses((v) => !v)}>{showPasses ? "Hide" : "Show"} {passes.length} passes</button>
          {showPasses && (
            <table className="mtr-table" style={{ marginTop: 8 }}>
              <thead><tr><th>#</th><th>Dir</th><th>From → to</th><th>Encoder</th><th>Gantry</th><th>Δ speed</th><th>Accel</th><th>Decel</th><th>rms</th></tr></thead>
              <tbody>{passes.slice(0, 200).map((p, i) => (
                <tr key={i}>
                  <td className="num">{i + 1}</td><td>{p.direction > 0 ? "→" : "←"}</td>
                  <td className="num">{p.start_mm.toFixed(0)} → {p.end_mm.toFixed(0)}</td>
                  <td className="num">{p.cruise_enc_mm_s.toFixed(1)}</td><td className="num">{p.cruise_gantry_mm_s?.toFixed(1) ?? "—"}</td>
                  <td className="num">{p.speed_error_pct != null ? `${p.speed_error_pct >= 0 ? "+" : ""}${p.speed_error_pct.toFixed(2)} %` : "—"}</td>
                  <td className="num">{Math.round(p.peak_accel_mm_s2)}</td><td className="num">{Math.round(p.peak_decel_mm_s2)}</td>
                  <td className="num">{p.resid_rms_mm != null ? p.resid_rms_mm.toFixed(3) : "—"}</td>
                </tr>))}</tbody>
            </table>
          )}
        </>
      )}

      <div className="enc-cal">
        <div>
          <b>Calibration</b>{" "}
          {cal ? <span className="muted">saved {new Date(cal.saved_at * 1000).toLocaleString()} from {cal.source}: {fmtPpm(cal.scale_ppm)}, lag {fmtMs(cal.lag_ms)}{s.scale_fitted ? ` · this ${what} differs by ${fmtPpm(s.scale_ppm - cal.scale_ppm)}` : ""}</span>
            : <span className="muted">none saved — the live view lines the two up from the last minute of motion.</span>}
        </div>
        {r.meteor_ratio && Math.abs(s.scale_ppm) >= 50 && (
          <div className="muted" style={{ marginTop: 6 }}>
            If the gantry is the reference, Meteor's cfg <code>[Encoder] Multiplier/Divider</code> would go from {r.meteor_ratio.current.multiplier}/{r.meteor_ratio.current.divider} to{" "}
            <b>{r.meteor_ratio.suggested.multiplier}/{r.meteor_ratio.suggested.divider}</b> ({fmtPpm(r.meteor_ratio.residual_ppm)} left). If the encoder is the reference, MachineMotion's
            axis-3 distances read {Math.abs(s.scale_ppm).toFixed(0)} ppm {s.scale_ppm > 0 ? "long" : "short"} instead. VPI changes neither.
          </div>
        )}
        {!confirm ? (
          <button type="button" className="cta sm" style={{ marginTop: 10 }} disabled={!s.scale_fitted || !s.lag_fitted || busy} onClick={() => { setConfirm(true); setMsg(null); }}
            title={!s.scale_fitted ? "needs 50 mm of travel" : !s.lag_fitted ? "needs motion" : undefined}>Use this {what} as the calibration…</button>
        ) : (
          <div className="mtr-confirm" style={{ marginTop: 10 }}>
            Save {fmtPpm(s.scale_ppm)} and lag {fmtMs(s.lag_ms)} as the encoder calibration{cal ? ", replacing the saved one" : ""}? VPI's record only.
            <button type="button" className="mtr-btn primary" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save"}</button>
            <button type="button" className="mtr-btn ghost" disabled={busy} onClick={() => setConfirm(false)}>Cancel</button>
          </div>
        )}
        {msg && <div className="muted" style={{ marginTop: 6 }}>{msg}</div>}
      </div>
    </>
  );
}
