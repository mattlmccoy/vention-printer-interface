import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { diffUrl, scoreBars, stepLayer, type DiffScores } from "../lib/diff_map.ts";

type Mode = "stage" | "layer";
const pct = (v: number) => `${Math.round(v * 100)}%`;

/** Analysis › Diff map: the amplified difference between two bed photos (mid-grey = unchanged,
 *  darker/lighter = the later photo is darker/lighter). Two stages of one layer, or the same stage on
 *  the previous layer; a strip shows how much changed on every layer, click a bar to open it. */
export function DiffMapCard({ run, base }: { run: string; base: string }) {
  const [mode, setMode] = useState<Mode>("stage");
  const [stage, setStage] = useState("post_heat");
  const [refStage, setRefStage] = useState("post_jet");
  const [gain, setGain] = useState(4);
  const [scores, setScores] = useState<DiffScores | null>(null);
  const [layer, setLayer] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    setBusy(true); setErr(null);
    api.diffScores(run, stage, mode === "stage" ? refStage : null)
      .then((s) => {
        setScores(s);
        if (s.stages.length && !s.stages.includes(stage)) setStage(s.stages[s.stages.length - 1]);
        if (s.layers.length && (layer == null || !s.layers.some((r) => r.layer === layer))) {
          setLayer([...s.layers].sort((a, b) => b.changed_frac - a.changed_frac)[0].layer);
        }
      })
      .catch((e) => setErr(String(e.message ?? e)))
      .finally(() => setBusy(false));
  }, [run, stage, refStage, mode]);

  const rows = scores?.layers ?? [];
  const row = rows.find((r) => r.layer === layer) ?? null;
  const stages = scores?.stages ?? [];
  const bars = scoreBars(rows, 36);
  const barW = rows.length ? Math.max(2, Math.min(10, Math.floor(520 / rows.length))) : 4;

  return (
    <div className="card">
      <h3>Diff map — what changed on the bed</h3>
      <div className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>
        Grey = unchanged · darker / lighter = the later photo is darker / lighter. Works on every run, no calibration needed.
      </div>
      <div className="chart-controls">
        <select value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
          <option value="stage">two stages of a layer</option>
          <option value="layer">layer vs previous layer</option>
        </select>
        <select value={stage} onChange={(e) => setStage(e.target.value)}>
          {(stages.length ? stages : [stage]).map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        {mode === "stage" && <>
          <span className="hint" style={{ marginTop: 0 }}>minus</span>
          <select value={refStage} onChange={(e) => setRefStage(e.target.value)}>
            {(stages.length ? stages : [refStage]).map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </>}
        <span className="hint" style={{ marginTop: 0 }}>gain</span>
        <select value={gain} onChange={(e) => setGain(Number(e.target.value))}>
          {[2, 4, 8, 16].map((g) => <option key={g} value={g}>×{g}</option>)}
        </select>
      </div>
      {err && <div className="chart-empty" style={{ minHeight: 60 }}>{err}</div>}
      {busy && !scores && <div className="chart-empty" style={{ minHeight: 60 }}>scoring every layer…</div>}
      {scores && rows.length === 0 && <div className="chart-empty" style={{ minHeight: 60 }}>No photo pairs for this comparison in this run.</div>}
      {rows.length > 0 && (
        <>
          <svg width={rows.length * barW} height={40} role="img" aria-label="change per layer" style={{ display: "block", maxWidth: "100%", cursor: "pointer" }}>
            {bars.map((b, i) => (
              <rect key={b.layer} x={i * barW} y={40 - b.h} width={Math.max(1, barW - 1)} height={b.h}
                fill={b.layer === layer ? "var(--accent)" : "var(--muted)"} onClick={() => setLayer(b.layer)}>
                <title>layer {b.layer}: {pct(rows[i].changed_frac)} changed</title>
              </rect>
            ))}
          </svg>
          <div className="chart-controls">
            <button className="small" onClick={() => layer != null && setLayer(stepLayer(rows, layer, -1))}>‹ prev</button>
            <b>layer {layer}{row?.cad_layer != null ? ` (CAD ${row.cad_layer})` : ""}</b>
            <button className="small" onClick={() => layer != null && setLayer(stepLayer(rows, layer, 1))}>next ›</button>
            {row && <span className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>
              {pct(row.changed_frac)} of the image changed · darkest {row.p1.toFixed(0)}, lightest +{row.p99.toFixed(0)} grey levels
              {mode === "layer" ? ` · vs layer ${row.ref_layer}` : ""}
            </span>}
          </div>
          {layer != null && (
            <img src={diffUrl(base, run, { layer, stage, refStage: mode === "stage" ? refStage : null, gain })}
              alt={`diff map, layer ${layer}`} style={{ width: "100%", maxWidth: 960, display: "block", borderRadius: "var(--radius)" }} />
          )}
        </>
      )}
    </div>
  );
}
