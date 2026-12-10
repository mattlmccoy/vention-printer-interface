import { useEffect, useState } from "react";
import { api } from "../../lib/api.ts";
import { cleanNum, type Gates } from "../../lib/format.ts";
import type { JobSnap, StatusPayload } from "../../lib/telemetry.ts";
import { CrossSection } from "../CrossSection.tsx";
import { groupByProject, splitArchived } from "../../lib/job_list.ts";
import type { Call } from "./types.ts";

type JobRow = Omit<JobSnap, "current_layer">;

/** Job tab = QUEUE ONLY. Browse the sliced jobs, preview layers, and select one (or clear to a
 *  manual print). Selecting a job just queues it — configuring parameters and starting the print
 *  happen on the Print tab (onGoPrint). This tab never starts a print. */
export function JobView({ status, gates, call, onGoPrint }: {
  status: StatusPayload | null; gates: Gates; call: Call; onGoPrint: () => void;
}) {
  const [jobs, setJobs] = useState<JobRow[]>([]);
  const [roots, setRoots] = useState<string[]>([]);
  const [preview, setPreview] = useState(1);
  const job = status?.job ?? null;
  const running = gates.printActive;
  const refresh = () => { api.jobs().then((r) => { setJobs(r.jobs as JobRow[]); setRoots(r.roots); }).catch(() => undefined); };
  useEffect(() => { refresh(); }, [gates.reachable, job?.path]);
  const { active, archived, selectedIsArchived } = splitArchived(jobs, job?.path ?? null);
  const groups = groupByProject(active);

  const row = (j: JobRow) => (
    <button key={j.path} className={job?.path === j.path ? "on" : ""} disabled={running} onClick={() => call("select job", () => api.selectJob(j.path))}>
      <span className="n"><span className={`kind ${(j.kind ?? (j.layer_count <= 1 ? "2D" : "3D")) === "2D" ? "k2d" : "k3d"}`} title={(j.kind ?? (j.layer_count <= 1 ? "2D" : "3D")) === "2D" ? "2D RIP print (single layer, multi-pass)" : "3D sliced part"}>{j.kind ?? (j.layer_count <= 1 ? "2D" : "3D")}</span>{j.label?.name ?? j.name}{j.label?.status && <span className={`status st-${j.label.status}`}>{j.label.status.replace(/_/g, " ")}</span>}</span><span className="m">{j.layer_count} × {cleanNum(j.layer_height_mm)} mm{(j.pages_per_layer ?? 1) > 1 ? ` · ${j.pages_per_layer} pages/layer` : ""}</span>
      <span className="m">{/^\d{8}_\d{6}/.test(j.folder) ? `${j.folder.slice(0, 8)} ${j.folder.slice(9, 11)}:${j.folder.slice(11, 13)} · ` : ""}{cleanNum(j.bbox_mm.x)} × {cleanNum(j.bbox_mm.y)} × {cleanNum(j.height_mm)} mm</span><span className={`m ${j.complete ? "" : "bad"}`}>{j.complete ? `${j.dpi} dpi` : "missing pages"}</span>
      {j.label && <span className="m lab" title={j.label.what}>{j.label.run_when ? `${j.label.run_when} · ` : ""}{j.name}{j.folder !== j.name ? ` · ${j.folder}` : ""}</span>}
    </button>
  );

  return (
    <div className="view fixed-page job-view">
      <div className="sec-h">choose a job</div>
      <div className="cards-2">
        <div className="card">
          <h3>sliced jobs<button className="small" onClick={refresh}>rescan</button></h3>
          <div className="hint" style={{ marginTop: 0, marginBottom: 8 }}>{roots.join(" · ") || "no jobs folder configured (vpi-serve --jobs-root)"}</div>
          <div className="job-groups">
            {groups.map((g) => (
              <details key={g.project} className="job-group" open={!g.collapsed || g.jobs.some((x) => x.path === job?.path)}>
                <summary>{g.project} ({g.jobs.length})</summary>
                <div className="job-list">{g.jobs.map(row)}</div>
              </details>
            ))}
            {jobs.length === 0 && <div className="hint">no job_info.json folders found. Slice a part with the Meteor RIP tool; its hot-folder archive is scanned.</div>}
            {jobs.length > 0 && active.length === 0 && <div className="hint">no active jobs — everything is archived.</div>}
          </div>
          {archived.length > 0 && (
            // key flips when the selected job moves into/out of the archive, so it opens to show it
            <details className="job-archive" open={selectedIsArchived} key={selectedIsArchived ? "sel" : "idle"}>
              <summary title="Jobs under the hot folder's _archive/">Archived ({archived.length})</summary>
              <div className="job-list" style={{ marginTop: 8 }}>{archived.map(row)}</div>
            </details>
          )}
          {job && <div className="row" style={{ marginTop: 10 }}><button className="small" disabled={running} onClick={() => call("clear job", api.clearJob)}>manual print (no job)</button></div>}
        </div>
        <div className="card">
          <h3>{job ? `${job.name} · preview` : "preview"}</h3>
          {job?.has_preview && (
            <div className="splash">
              <img src={api.jobPreviewUrl(job.folder)} alt={`${job.name} render`} onError={(e) => { (e.currentTarget.parentElement as HTMLElement).hidden = true; }} />
              <div className="cap">slicer render</div>
            </div>
          )}
          <CrossSection job={job} layer={preview} />
          {job && (job.pages_per_layer ?? 1) > 1 && <div className="hint">{job.pages_per_layer} pages per layer (one per jet stroke): this view shows stroke 1 of each layer. Print in MetPrint hot-folder mode with {job.pages_per_layer} jet passes.</div>}
          {job && <div className="slider"><span>1</span><input type="range" min={1} max={job.layer_count} value={Math.min(preview, job.layer_count)} onChange={(e) => setPreview(Number(e.target.value))} /><span>{job.layer_count}</span><b style={{ color: "var(--fg-strong)" }}>layer {Math.min(preview, job.layer_count)}</b></div>}
        </div>
      </div>

      <div className="card" style={{ marginTop: 12, display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        {job ? (
          <>
            <span>Queued <b>{job.name}</b> — {job.layer_count} × {job.layer_height_mm} mm.{job.archived ? " (archived)" : ""}</span>
            <span className="spacer" style={{ flex: 1 }} />
            {!job.archived && (
              <button className="small" disabled={running}
                title="Move this job into the hot folder's _archive/ — kept in history, out of the active list. Use once a print is complete."
                onClick={() => { if (window.confirm(`Archive "${job.name}"?\n\nIt moves into the hot folder's _archive/ — kept for history, out of the active jobs list. Do this once the print is complete.`)) call("archive job", () => api.archiveJob(job.folder).then(refresh)); }}>
                Archive job
              </button>
            )}
            <button className="cta primary" disabled={running} onClick={onGoPrint}>Configure → prime → start on Print →</button>
          </>
        ) : (
          <span className="hint" style={{ marginTop: 0 }}>Select a job to queue it, then configure it, prime the bed for it and start it from the <b>Print</b> tab. (Or “manual print” to run without a sliced job.)</span>
        )}
      </div>
    </div>
  );
}
