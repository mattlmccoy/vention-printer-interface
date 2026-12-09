import { useState } from "react";
import { api } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import { pct, printCheckUrl, streakText, verdictLabel, type PrintCheckReport, type PrintCheckSummary } from "../lib/print_check.ts";

const tone = (v?: string | null) => v === "good" ? "var(--live)" : v === "check" ? "var(--warn)" : v === "bad" ? "var(--err)" : undefined;

/** Analysis › Print check: per printing layer, where binder actually landed (before/after-jetting
 *  photos) vs the slice, with coverage per Meteor swath and streaks along the scan (dead nozzles). */
export function PrintCheckCard({ run, base, gates }: { run: string; base: string; gates: Gates }) {
  const [folder, setFolder] = useState("");
  const [summary, setSummary] = useState<PrintCheckSummary | null>(null);
  const [rep, setRep] = useState<PrintCheckReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const checkAll = () => {
    if (!folder) return;
    setBusy(true); setErr(null); setRep(null);
    api.printCheckSummary(run, folder).then(setSummary).catch((e) => setErr(String(e.message ?? e))).finally(() => setBusy(false));
  };
  const open = (layer: number) => {
    setBusy(true); setErr(null);
    api.printCheck(run, layer, folder).then(setRep).catch((e) => setErr(String(e.message ?? e))).finally(() => setBusy(false));
  };

  return (
    <div className="card">
      <h3>Print check — where binder landed</h3>
      <div className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>
        Compares each layer's bed photos (before and after jetting) with its slice. Coverage per swath, and streaks along the scan where a group of nozzles didn't print.
        Needs a bed calibration; best with the pre-jet photo turned on (Settings › capture stages).
      </div>
      <div className="chart-controls">
        <span className="hint" style={{ marginTop: 0 }}>CAD job folder</span>
        <input type="text" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="job folder name" style={{ width: 200 }} />
        <button className="cta primary sm" disabled={!gates.reachable || !folder || busy} onClick={checkAll}>{busy ? "checking…" : "Check all layers"}</button>
      </div>
      {err && <div className="chart-empty" style={{ minHeight: 60 }}>{err}</div>}
      {summary && (summary.layers.length === 0
        ? <div className="chart-empty" style={{ minHeight: 60 }}>No after-jetting photos in this run.</div>
        : (
          <div style={{ overflowX: "auto" }}>
            <table className="mtr-table">
              <thead><tr><th>layer</th><th>result</th><th>coverage</th><th>overspray</th><th>streaks</th><th>low swaths</th></tr></thead>
              <tbody>
                {summary.layers.map((l) => (
                  <tr key={l.layer} onClick={() => open(l.layer)} style={{ cursor: "pointer" }} className={rep?.layer === l.layer ? "on" : ""}>
                    <td>{l.layer}{l.cad_layer != null ? ` (CAD ${l.cad_layer})` : ""}</td>
                    <td style={{ color: tone(l.verdict) }}>{verdictLabel(l.verdict, l.status)}</td>
                    <td>{pct(l.coverage)}</td><td>{pct(l.overspray)}</td><td>{l.streaks || "—"}</td><td>{l.low_swaths || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      {rep && rep.status !== "ok" && <div className="chart-empty" style={{ minHeight: 60 }}>{rep.message || verdictLabel(undefined, rep.status)}</div>}
      {rep && rep.status === "ok" && rep.layer != null && (
        <>
          <div className="statrow">
            <div className="stat"><span className="k">layer {rep.layer}</span><span className="v" style={{ color: tone(rep.verdict) }}>{verdictLabel(rep.verdict)}</span></div>
            <div className="stat"><span className="k">coverage</span><span className="v">{pct(rep.coverage)}</span></div>
            <div className="stat"><span className="k">overspray</span><span className="v">{pct(rep.overspray)}</span></div>
            <div className="stat"><span className="k">slice match</span><span className="v">{pct(rep.iou)}</span></div>
          </div>
          <img src={printCheckUrl(base, run, rep.layer, folder)} alt={`print check overlay, layer ${rep.layer}`} style={{ maxWidth: 520, width: "100%", display: "block", borderRadius: "var(--radius)", marginTop: 8 }} />
          <div className="hint" style={{ textTransform: "none", letterSpacing: 0 }}>
            Slice frame, scan left to right. Grey = printed as planned · red = planned, not printed · blue = printed outside the part.
            {rep.used_pre_jet ? "" : " No pre-jet photo: judged from the after photo alone (less reliable)."}
          </div>
          {(rep.streaks?.length ?? 0) > 0 && (
            <div className="grid-gap" style={{ marginTop: 8 }}>
              <b>Streaks along the scan (possible dead nozzles)</b>
              {rep.streaks!.map((s, i) => <span key={i} className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>{streakText(s)}</span>)}
            </div>
          )}
          {rep.has_swaths ? (
            <div style={{ overflowX: "auto", marginTop: 8 }}>
              <table className="mtr-table">
                <thead><tr><th>swath</th><th>dir</th><th>rows (mm)</th><th>Meteor</th><th>coverage</th></tr></thead>
                <tbody>
                  {rep.swaths!.map((s) => (
                    <tr key={s.index}>
                      <td>{s.index}</td><td>{s.reverse ? "←" : "→"}</td><td>{s.y0_mm.toFixed(1)}–{s.y1_mm.toFixed(1)}</td>
                      <td>{s.printed_by_meteor ? "printed" : "not printed"}</td>
                      <td style={{ color: s.flag === "low" ? "var(--err)" : undefined }}>{s.expected ? pct(s.coverage) : "no part"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <div className="hint" style={{ textTransform: "none", letterSpacing: 0 }}>No Meteor swath list saved for this layer (recorded from 0.29.0 on, when Meteor drives the print).</div>}
        </>
      )}
    </div>
  );
}
