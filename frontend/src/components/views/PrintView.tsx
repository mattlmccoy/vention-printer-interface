import { useEffect, useRef, useState, type ReactNode } from "react";
import { maintenanceView } from "../../lib/maintenance.ts";
import { api } from "../../lib/api.ts";
import { cleanNum, fmtMm, fmtSecs, heightMismatch, singleStepConfirm, type Gates } from "../../lib/format.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { compilePrint, describeStep, type PrintSettings } from "../../lib/print_settings.ts";
import { phrase, currentTimelineIndex, currentStage, PHASE_LABEL, TIMELINE_NOISE } from "../../lib/timeline.ts";
import { estimateDurationS } from "../../lib/estimate.ts";
import { refillPrompt } from "../../lib/feed_budget.ts";
import { CrossSection } from "../CrossSection.tsx";
import { RoutinePanel } from "../RoutinePanel.tsx";
import { PrintConfigurator } from "./PrintConfigurator.tsx";
import { PrintNozzleCard } from "../PrintNozzleCard.tsx";
import { PlacementCard } from "../PlacementCard.tsx";
import { parseCaptures, type Capture } from "../../lib/vision.ts";
import { layerAccuracySummary, parseLayerAccuracy, type LayerAccuracy } from "../../lib/motion.ts";
import type { Call } from "./types.ts";
import { QuickActions } from "../QuickActions.tsx";
import { EditBar, EditPageButton, useEditPage } from "../EditPage.tsx";

const CMP_STAGES = ["pre_jet", "post_jet", "post_heat"] as const;
const CMP_STAGE_LABEL: Record<string, string> = { pre_jet: "pre-jet", post_jet: "post-jet", post_heat: "post-heat" };

export function PrintView({ status, gates, call, base, onJob, onRuns, onMeteor }: { status: StatusPayload | null; gates: Gates; call: Call; base: string; onJob: () => void; onRuns: () => void; onMeteor?: () => void }) {
  const ep = useEditPage("print");
  const c = status?.controller;
  const r = status?.print;
  const t = c?.telemetry ?? null;
  const job = status?.job ?? null;
  const plan = (r?.plan as unknown as PrintSettings | null) ?? null;
  const steps = plan ? compilePrint(plan) : [];
  const active = !!r && (r.state === "running" || r.state === "paused");
  const paused = r?.state === "paused";
  const isMacro = !!r?.macro;

  // The active timeline row auto-scrolls into view as the print advances (running only — while paused
  // the operator is scrolling the list themselves to pick a jump target, so we don't yank it).
  const activeRowRef = useRef<HTMLButtonElement | null>(null);

  // science-cam stills for the running recording, polled so the CAD-vs-actual compare fills in live.
  const recRun = status?.recording.run ?? null;
  const [caps, setCaps] = useState<Capture[]>([]);
  const [cmpStage, setCmpStage] = useState<string>("post_jet");
  // Layer height picked on the configurator (may be unsaved): the Routine feed ratio reads it.
  const [printingDrop, setPrintingDrop] = useState<number | null>(null);
  useEffect(() => {
    if (!recRun) { setCaps([]); return; }
    let live = true;
    const load = () => api.visionCaptures(recRun).then((rc) => { if (live) setCaps(parseCaptures(rc)); }).catch(() => undefined);
    load();
    const id = window.setInterval(load, 4000);
    return () => { live = false; window.clearInterval(id); };
  }, [recRun]);

  const total = plan ? estimateDurationS(plan) : 0;
  const remaining = r && total ? Math.max(0, total * (1 - r.step_index / Math.max(r.n_steps, 1))) : null;
  const thickness = plan && r ? (plan[r.phase as "thin_precoat" | "printing" | "postcoat"]?.layer_thickness_mm ?? 2) : 2;
  // Only meaningful while printing: at finish the part is driven to part_max, so the measured
  // displacement no longer tracks the layer height.
  const mismatch = active && r ? heightMismatch(r.part_height_measured_mm, r.part_height_mm, thickness) : false;
  const printLayer = r && r.phase === "printing" ? r.layer - (plan?.thin_precoat.n_layers ?? 0) : 0;
  const shownLayer = active && printLayer > 0 ? printLayer : (job ? 1 : 0);

  // Finish summary: shown when a print ends. Build-piston accuracy is pulled from the just-finished
  // run's layer_accuracy.csv (newest recording).
  const finished = r?.state === "done" || r?.state === "aborted" || r?.state === "fault";
  const [finishRows, setFinishRows] = useState<LayerAccuracy[] | null>(null);
  const [accuracyLoading, setAccuracyLoading] = useState(false);
  useEffect(() => {
    if (!finished) { setFinishRows(null); setAccuracyLoading(false); return; }
    let live = true;
    setAccuracyLoading(true);
    (async () => {
      try {
        const { runs } = await api.recordings();
        const newest = runs.length ? runs[runs.length - 1] : null;
        const csv = newest ? await api.recordingFileText(newest.run, "layer_accuracy.csv") : "";
        if (live) setFinishRows(csv ? parseLayerAccuracy(csv) : null);
      } catch {
        if (live) setFinishRows(null);
      } finally {
        if (live) setAccuracyLoading(false);
      }
    })();
    return () => { live = false; };
  }, [finished, r?.state]);
  const pct = r && r.n_steps ? Math.round((100 * r.step_index) / r.n_steps) : 0;
  const label = !status ? "OFFLINE" : isMacro && active ? r!.macro!.replace("_", " ").toUpperCase() : r?.state === "running" ? "PRINTING" : r?.state === "paused" ? "PAUSED" : (r?.state ?? "idle").toUpperCase();
  const stagePh = plan && r ? plan[r.phase as "thin_precoat" | "printing" | "postcoat"] : undefined;
  const stageOffset = plan && r ? (r.phase === "printing" ? plan.thin_precoat.n_layers : r.phase === "postcoat" ? plan.thin_precoat.n_layers + plan.printing.n_layers : 0) : 0;
  const stageStep = r ? Math.max(1, r.layer - stageOffset) : 0;
  const stageName = r ? (PHASE_LABEL[r.phase] ?? r.phase) : "";
  const stageLine = !isMacro && r?.state === "done" ? "complete" : (!isMacro && active && stageName) ? `${stageName}${stagePh ? ` · ${stageStep}/${stagePh.n_layers} · ${cleanNum(stagePh.layer_thickness_mm, 3)} mm` : ""}` : "";
  const problems: Array<[string, "bad" | "warn"]> = [];
  if (t?.estop_triggered) problems.push(["e-stop asserted", "bad"]);
  if (t?.estop_triggered === null && gates.connected) problems.push(["e-stop status unknown", "warn"]);
  if (t?.drives_ready === false) problems.push(["drives not ready", "bad"]);
  if (t && !t.health_ok) problems.push(["controller health bad", "bad"]);
  if (c?.read_error) problems.push(["telemetry read error", "bad"]);
  if (job && !job.complete) problems.push([`job missing pages ${job.missing_pages.slice(0, 5).join(", ")}`, "bad"]);

  // ---- timeline rows (meaningful actions), grouped by phase/layer; jump-to-step while paused.
  const timelineRows = steps.filter((s) => !TIMELINE_NOISE.has(s.kind));
  const activeStepIdx = r?.current_step?.index ?? -1;
  const curRowIndex = currentTimelineIndex(timelineRows, activeStepIdx);
  const curStage = active ? currentStage(timelineRows, activeStepIdx, plan) : null;
  useEffect(() => {
    if (paused || curRowIndex < 0) return; // don't fight the operator's manual scroll while paused
    const el = activeRowRef.current;
    if (!el) return;
    const smooth = !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ block: "nearest", behavior: smooth ? "smooth" : "auto" });
  }, [curRowIndex, paused]);
  const timelineNodes: ReactNode[] = [];
  let lastGroup = "";
  for (const s of timelineRows) {
    const group = `${s.phase}${s.layer ? ` · layer ${s.layer}` : ""}`;
    if (group !== lastGroup) { lastGroup = group; timelineNodes.push(<div key={`h${s.index}`} className="tl-head">{group}</div>); }
    const isCur = s.index === curRowIndex;
    timelineNodes.push(
      <button key={s.index} ref={isCur ? activeRowRef : undefined} className={`tl-row${isCur ? " on" : ""}`} disabled={!paused}
        onClick={() => { if (paused && window.confirm(`Jump to step ${s.index}? The routine continues from there — you are responsible for the machine state.`)) call("seek", () => api.printSeek(s.index)); }}>
        <span className="n">{s.index}</span><span className="l">{phrase(s, plan) || describeStep(s)}</span>
      </button>
    );
  }

  const stateCls = r?.state === "fault" ? "fault" : active ? "run" : "idle";
  // shownLayer is the PRINTING layer; captures carry cadLayer (printing index) — match on that, not
  // the absolute build layer, or the compare silently never lines up once there are precoats.
  const capLayer = (c: Capture) => c.cadLayer ?? c.layer;
  const shownCap = caps.find((c) => capLayer(c) === shownLayer && c.stage === cmpStage) ?? null;
  const layerHasCaps = caps.some((c) => capLayer(c) === shownLayer);
  const imaging = (
    <div className="card imaging-card">
      <h3>{job ? `${job.name} · layer ${shownLayer}${job.layer_count ? ` of ${job.layer_count}` : ""}` : "layer"}
        {layerHasCaps && <span className="seg sm">{CMP_STAGES.map((s) => <button key={s} type="button" className={cmpStage === s ? "on" : ""} onClick={() => setCmpStage(s)}>{CMP_STAGE_LABEL[s]}</button>)}</span>}
      </h3>
      {shownCap ? (
        <div className="compare-2">
          <div className="cmp"><div className="cmp-h">CAD slice</div><CrossSection job={job} layer={shownLayer} /></div>
          <div className="cmp"><div className="cmp-h">science cam · {CMP_STAGE_LABEL[cmpStage]}</div><img className="cam-panel-img cmp-img" src={`${base}${shownCap.url}`} alt={`science cam layer ${shownLayer} ${cmpStage}`} onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = "none"; }} /></div>
        </div>
      ) : (
        <>
          <CrossSection job={job} layer={shownLayer} />
          <div className="hint" style={{ marginTop: 10 }}>The science-cam still appears here beside the CAD slice once the science camera captures this layer/stage (during a recorded print).</div>
        </>
      )}
      <div className="bar" style={{ marginTop: 12 }}><i className="layer" style={{ width: `${job && job.layer_count ? Math.round((100 * (active ? Math.max(printLayer - 1, 0) : 0)) / job.layer_count) : 0}%` }} /></div>
      <div className="bar-lbl">{job ? `${active ? Math.max(printLayer - 1, 0) : 0} of ${job.layer_count} layers printed` : "no job selected"}</div>
    </div>
  );
  const timeline = timelineRows.length > 0 ? (
    <div className="card timeline-card">
      <h3>timeline<span className="hint" style={{ textTransform: "none", letterSpacing: 0, fontWeight: 400 }}>{paused ? "click a step to jump" : "pause to jump"}</span></h3>
      <div className="timeline">{timelineNodes}</div>
      {curStage && (
        <div className={`tl-now${paused ? " paused" : ""}`}>
          <span className="tl-now-lbl">{paused ? "paused at" : "now"}</span>
          <span className="tl-now-action">{curStage.action}</span>
          <span className="tl-now-group">{curStage.group} · step {curStage.stepIndex}</span>
        </div>
      )}
    </div>
  ) : null;

  return (
    <div className="view print-view">
      <QuickActions gates={gates} call={call} status={status} editing={ep.editing} hidden={ep.hidden} onToggle={ep.toggleHidden} />
      <EditBar ep={ep} />
      {/* command strip — state, progress, primary actions (always) */}
      <div className="cmdbar">
        <span className={`state-pill ${stateCls}`}>{label}</span>
        <span className="cmd-name">{job ? job.name : "manual print"}</span>
        {stageLine && <span className="stage-badge">{stageLine}</span>}
        {active && (
          <div className="cmd-prog">
            <div className="bar" style={{ margin: 0 }}><i style={{ width: `${pct}%` }} /></div>
            <div className="bar-lbl" style={{ marginTop: 4 }}>{pct}% · step {r?.step_index ?? 0} of {r?.n_steps ?? 0}{remaining !== null ? ` · ~${fmtSecs(remaining)} left` : ""}</div>
          </div>
        )}
        {refillPrompt(r) && <div className="refill-prompt" role="alert">{refillPrompt(r)}</div>}
        {r && maintenanceView(r).banner && <div className="refill-prompt" role="status" data-testid="maintenance-banner">{maintenanceView(r).banner}</div>}
        <span className="spacer" />
        <div className="cmd-actions">
          {/* no print running: NOZZLE MAINTENANCE / DONE live in the quick-actions bar */}
          {r && active && maintenanceView(r).button && <button className="cta sm" disabled={!gates.controllable}
            title="Finish a pass in flight, then park the printhead at the maintenance position with everything held"
            onClick={() => call("nozzle maintenance", api.printMaintenance)}>NOZZLE MAINTENANCE</button>}
          {r?.state === "running" && <button className="cta sm danger" disabled={!gates.connected} onClick={() => call("pause", api.printPause)}>PAUSE</button>}
          {r?.state === "paused" && <button className="cta sm primary" disabled={!gates.controllable} onClick={() => call(r.single_step ? "step" : "resume", r.single_step ? api.printStep : api.printResume)}>{r.single_step ? "NEXT STEP" : "RESUME"}</button>}
          {active
            ? <button className="cta sm danger" disabled={!gates.connected} onClick={() => call("abort", api.printAbort)}>ABORT</button>
            : (!job && <button className="cta sm primary" onClick={onJob}>CHOOSE A JOB</button>)}
        </div>
      </div>

      {(problems.length > 0 || mismatch) && (
        <div className="chips">{problems.map(([txt, cls]) => <span key={txt} className={`chip ${cls}`}>{txt}</span>)}{mismatch && <span className="chip warn">part height differs from print_settings ({fmtMm(r?.part_height_mm, 1)})</span>}</div>
      )}

      {finished && r && (() => {
        const label2 = r.state === "done" ? "PRINT COMPLETE" : r.state === "aborted" ? "PRINT ABORTED" : "PRINT FAULTED";
        const cls = r.state === "done" ? "done" : "bad";
        const layersDone = r.state === "done" ? r.n_layers : r.layer;
        const acc = finishRows ? layerAccuracySummary(finishRows) : null;
        const hasAcc = acc !== null && acc.n > 0;
        // Measured height = the last known settled build-piston displacement from the run (NOT live
        // status, which reads part_max after the finish move). Commanded = the compiled height.
        const measuredRows = (finishRows ?? []).filter((x) => x.actual_cum_mm != null);
        const measuredFinal = measuredRows.length ? (measuredRows.at(-1)!.actual_cum_mm as number) : null;
        const dHeight = measuredFinal != null ? measuredFinal - r.part_height_mm : null;
        const accCell = hasAcc ? `${acc!.meanAbsDevMm!.toFixed(3)} mm` : accuracyLoading ? "…" : "—";
        return (
          <div className={`card finish-card ${cls}`}>
            <div className="finish-head">
              <span className={`state-pill ${cls === "done" ? "run" : "fault"}`}>{label2}</span>
              <span className="cmd-name">{job ? job.name : "manual print"}</span>
              <span className="spacer" />
              <button className="cta sm" onClick={onRuns}>View in Runs →</button>
              <button className="cta sm primary" onClick={onJob}>{job ? "Print again" : "New print"}</button>
            </div>
            {r.state === "aborted" && r.reason ? <div className="finish-reason">stopped: {r.reason}</div> : null}
            <div className="finish-stats">
              <div className="fstat"><b>{layersDone}<small> / {r.n_layers}</small></b><span>layers</span></div>
              <div className="fstat"><b>{fmtSecs(r.elapsed_s)}</b><span>duration</span></div>
              <div className="fstat"><b>{fmtMm(r.part_height_mm, 2)}</b><span>commanded height</span></div>
              <div className="fstat"><b>{measuredFinal != null ? fmtMm(measuredFinal, 2) : "—"}</b><span>measured height</span></div>
              <div className="fstat"><b>{dHeight != null ? `${dHeight >= 0 ? "+" : ""}${dHeight.toFixed(2)} mm` : "—"}</b><span>height Δ (meas − cmd)</span></div>
              <div className="fstat"><b>{accCell}</b><span>build-piston mean |dev|{hasAcc ? ` · n=${acc!.n}` : ""}</span></div>
              <div className="fstat"><b>{hasAcc ? `${acc!.maxAbsDevMm!.toFixed(3)} mm` : "—"}</b><span>max |dev|{hasAcc && acc!.maxLayer != null ? ` · layer ${acc!.maxLayer}` : ""}</span></div>
            </div>
            {!hasAcc && !accuracyLoading ? <div className="hint" style={{ marginTop: 10 }}>Per-layer build-piston accuracy appears here from the recorded run (needs telemetry during the print).</div> : null}
          </div>
        );
      })()}

      {active && (
        <label className="row single-step-row" title="Pause after each step. Off resumes continuous running.">
          <input type="checkbox" checked={!!r?.single_step} disabled={!gates.controllable} onChange={(e) => { const on = e.target.checked; const ask = singleStepConfirm(on, r?.state); if (ask && !window.confirm(ask)) return; call("single-step", () => api.setSingleStep(on)); }} /> single-step (pause after each step)
        </label>
      )}

      <PrintNozzleCard status={status} onOpenMeteor={onMeteor} />

      {/* body — active shows the live print; otherwise configure + start (job or manual) right here */}
      {active ? (
        <div className="print-grid">
          {imaging}
          {timeline ?? <div className="card"><h3>ready</h3><div className="hint">the timeline appears when a print is compiled.</div></div>}
        </div>
      ) : (
        <>
          <div className="sec-h sec-h-edit">{job ? `configure & start · ${job.name}` : "configure & start · manual print"}<EditPageButton ep={ep} /></div>
          {job && <PlacementCard />}
          <PrintConfigurator status={status} gates={gates} call={call} ep={ep} onPrintingDrop={setPrintingDrop} onStarted={() => { /* status poll flips to the live layout */ }} />
        </>
      )}

      {/* Print Parameters — collapsible drawer, open by default (operators tune these each run) */}
      <details className="rp-drawer" open>
        <summary>Print Parameters</summary>
        <div className="body"><RoutinePanel gates={gates} call={call} printingDropMm={printingDrop} /></div>
      </details>
    </div>
  );
}
