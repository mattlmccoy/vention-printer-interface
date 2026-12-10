import { useEffect, useState } from "react";
import { api } from "../../lib/api.ts";
import { cleanMissingInput, headBins, missingText, usedShare, type NozzleUsage } from "../../lib/nozzle_coverage.ts";

const BINS = 200;

/** Meteor › Nozzle coverage: for a sliced job, which head nozzles each layer uses, with Meteor's
 *  missing nozzles (or a what-if list) marked, so a dead nozzle that will hit the part is known
 *  before printing. */
export function NozzleCoveragePanel({ base, onUsage }: { base: string; onUsage?: (u: NozzleUsage | null) => void }) {
  const [jobs, setJobs] = useState<{ folder: string; name: string; layer_count: number }[]>([]);
  const [folder, setFolder] = useState("");
  const [whatIf, setWhatIf] = useState("");
  const [applied, setApplied] = useState<string | null>(null);
  const [u, setU] = useState<NozzleUsage | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.jobs().then((r) => {
      const list = r.jobs.map((j) => ({ folder: j.folder, name: j.name, layer_count: j.layer_count }));
      setJobs(list);
      if (list.length && !folder) setFolder(list[0].folder);
    }).catch((e) => setErr(String(e.message ?? e)));
  }, []);

  useEffect(() => {
    if (!folder) return;
    setBusy(true); setErr(null);
    api.nozzleUsage(folder, applied).then((r) => { setU(r); onUsage?.(r); })
      .catch((e) => { setU(null); onUsage?.(null); setErr(String(e.message ?? e)); }).finally(() => setBusy(false));
  }, [folder, applied]);

  const n = u?.nozzles_per_head ?? 2000;
  const bins = u ? headBins(u.per_nozzle_layers, n, BINS) : [];
  const hits = (u?.missing ?? []).filter((m) => m.hits_part);
  const mapUrl = folder ? `${base}/api/jobs/by-folder/${encodeURIComponent(folder)}/nozzle-usage.png${applied != null ? `?missing=${encodeURIComponent(applied)}` : ""}` : "";

  // Two cards; Meteor › Nozzles places them in its main column.
  return (
    <>
      <div className="mtr-card">
        <h3>Nozzle coverage</h3>
        <p className="sub">Which of the head's nozzles each layer of a job uses, and whether a missing nozzle will hit the part. Image rows map one-to-one onto nozzles at 720 dpi.</p>
        <div className="mtr-row">
          <select value={folder} onChange={(e) => setFolder(e.target.value)} style={{ maxWidth: 360 }}>
            {jobs.map((j) => <option key={j.folder} value={j.folder}>{j.name} · {j.layer_count} layers</option>)}
          </select>
          {busy && <span className="mtr-note">reading the slices…</span>}
        </div>
        {err && <div className="mtr-empty">{err}</div>}
        {u && (
          <>
            <div className="mtr-sect">
              <div className="t">Head ({n} nozzles)</div>
              <svg viewBox={`0 0 ${BINS} 24`} preserveAspectRatio="none" style={{ width: "100%", height: 36, display: "block" }} role="img" aria-label="nozzles used across the head">
                <rect x={0} y={0} width={BINS} height={24} fill="var(--bg-deep)" />
                {bins.map((v, i) => v > 0 && <rect key={i} x={i} y={24 - 24 * v} width={1} height={24 * v} fill="var(--muted)" />)}
                {u.missing.map((m) => {
                  const x = ((m.plane_nozzle - 1) / n) * BINS;
                  return <rect key={`${m.head}:${m.nozzle}`} x={x} y={0} width={0.8} height={24} fill={m.hits_part ? "var(--err)" : "var(--warn)"} />;
                })}
              </svg>
              <div className="mtr-note">nozzle 1 ← → {n} · bar height = how many layers use that nozzle · red = missing nozzle under the part</div>
            </div>
            <div className="kv" style={{ marginTop: 12 }}>
              <span>uses</span><span className="v">{usedShare(u.used_span, n)}{u.used_span ? ` · nozzles ${u.used_span[0]}–${u.used_span[1]}` : ""}</span>
              <span>swaths per layer</span><span className="v">{u.swaths_needed}{u.beyond_one_swath ? " (wider than one head pass)" : ""}</span>
              <span>missing nozzles</span><span className="v">{u.missing.length === 0 ? "none" : `${u.missing.length}, ${hits.length} under the part`} · from {u.missing_source === "meteor" ? "Meteor's list" : u.missing_source === "query" ? "your what-if list" : "nowhere (Meteor not connected)"}</span>
              <span>image offset</span><span className="v">{u.y_offset_px} rows ({u.offset_source})</span>
            </div>
            {hits.length > 0 && (
              <div className="mtr-sect">
                <div className="t">Will hit the part</div>
                {hits.map((m) => <div key={`${m.head}:${m.nozzle}`} className="mtr-note" style={{ color: "var(--err)" }}>{missingText(m)}</div>)}
              </div>
            )}
          </>
        )}
        <div className="mtr-sect">
          <div className="t">What if</div>
          <div className="mtr-row">
            <input value={whatIf} onChange={(e) => setWhatIf(e.target.value)} placeholder="e.g. 1:300, 1:1187" style={{ width: 220 }} />
            <button className="mtr-btn" onClick={() => setApplied(cleanMissingInput(whatIf))}>Check these nozzles</button>
            {applied != null && <button className="mtr-btn ghost" onClick={() => { setApplied(null); setWhatIf(""); }}>Use Meteor's list</button>}
          </div>
        </div>
      </div>
      <div className="mtr-card">
        <h3>Usage map</h3>
        <p className="sub">Layers top to bottom, nozzles left to right (cropped to the part). Darker = more ink. Red columns = missing nozzles, bright where they hit the part.</p>
        {mapUrl && u && <img src={mapUrl} alt={`nozzle usage map for ${u.job}`} style={{ width: "100%", display: "block", borderRadius: "var(--radius)", imageRendering: "pixelated" }} />}
      </div>
    </>
  );
}
