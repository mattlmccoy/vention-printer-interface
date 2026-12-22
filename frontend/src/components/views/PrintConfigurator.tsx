import { useEffect, useRef, useState } from "react";
import { Board } from "../Board.tsx";
import type { EditPageState } from "../EditPage.tsx";
import { api, type FeedBudgetPayload, type MeteorStatus } from "../../lib/api.ts";
import { feedBudgetLine, type BudgetTone } from "../../lib/feed_budget.ts";
import { printFlow, type PrimeStatus } from "../../lib/print_flow.ts";
import { estimateDurationS } from "../../lib/estimate.ts";
import { cleanNum, fmtSecs, type Gates } from "../../lib/format.ts";
import { CAPTURE_STAGES, CAPTURE_STAGE_LABEL, feedRatioWarnings, multipassMismatch, purgePosition, toggleCaptureStage, totalLayers, totalThickness, validate, type PrintSettings } from "../../lib/print_settings.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { NumberField } from "../NumberField.tsx";
import { Toggle } from "../Toggle.tsx";
import { LAYER_HEIGHTS_MM, snapLayerHeightMm } from "../../lib/layer_height.ts";
import { loadOverviewTimelapse, saveOverviewTimelapse } from "../../lib/timelapse_settings.ts";
import { meteorOffWarning } from "../../lib/meteor.ts";
import { planDiff, rebasePlan } from "../../lib/plan_patch.ts";
import type { Call } from "./types.ts";

const BUDGET_LINE_CLASS: Record<BudgetTone, string> = { ok: "okline", warn: "warnline", bad: "errline" };

const BUDGET = 145;
function num(v: string, fb: number): number { const n = Number(v); return v !== "" && Number.isFinite(n) ? n : fb; }

/** Configure + START a print. Lives on the Print tab (the Job tab only queues a job). Works for the
 *  selected sliced job (status.job) or a manual print (no job): edits print_settings, validates,
 *  and calls api.printStart directly — no navigation. `onStarted` fires once a start is accepted. */
export function PrintConfigurator({ status, gates, call, onStarted, ep, onPrintingDrop }: {
  status: StatusPayload | null; gates: Gates; call: Call; onStarted: () => void; ep: EditPageState;
  onPrintingDrop?: (mm: number | null) => void; // the layer height picked here, unsaved or not
}) {
  const [plan, setPlan] = useState<PrintSettings | null>(null);
  const printingDrop = plan ? plan.printing.layer_thickness_mm : null;
  useEffect(() => { onPrintingDrop?.(printingDrop); }, [printingDrop]);
  // The plan as last loaded/saved: edits are saved as changes against it, never as a whole copy.
  const [base, setBase] = useState<PrintSettings | null>(null);
  const [dirty, setDirty] = useState(false);
  const [single, setSingle] = useState(false);
  const [name, setName] = useState("");
  const [meteor, setMeteor] = useState<MeteorStatus | null>(null);
  // Is the captured bed ready for THIS plan? null = the operator didn't say (never "ready").
  const [prime, setPrime] = useState<PrimeStatus | null>(null);
  const refreshPrime = () => api.primed()
    .then((r) => setPrime(r.status ?? (r.primed ? null : { state: "none", reason: "the bed hasn't been primed" })))
    .catch(() => setPrime(null));
  const [budget, setBudget] = useState<FeedBudgetPayload | null>(null); // feed powder vs this print's demand
  const [mpDismissed, setMpDismissed] = useState(false); // dismissable multipass-mismatch warning (#7)
  const [minWait, setMinWait] = useState(0.25); // the operator's real wait floor, for a matching estimate (#6)
  const [overviewTl, setOverviewTl] = useState(() => loadOverviewTimelapse(typeof localStorage === "undefined" ? null : localStorage));
  const job = status?.job ?? null;
  const running = gates.printActive;

  const refresh = () => {
    api.printSettings().then((r) => {
      const server = r.plan as unknown as PrintSettings;
      // A reload (connection blip, job change) keeps unsaved edits on top instead of wiping them.
      if (dirty && plan && base) setPlan(rebasePlan(server as never, base as never, plan as never) as unknown as PrintSettings);
      else { setPlan(server); setDirty(false); }
      setBase(server); setMinWait(r.min_wait_s ?? 0.25);
    }).catch(() => undefined);
    api.meteorStatus().then(setMeteor).catch(() => setMeteor(null));
    // A print is refused (409) unless the bed is primed for THIS plan; fetch it so we can guide to
    // Priming rather than let START fail. The tab remounts, so a fresh capture is picked up on return.
    refreshPrime();
    api.printFeedBudget().then(setBudget).catch(() => setBudget(null));
  };
  useEffect(() => { refresh(); }, [gates.reachable, job?.path]);
  // Re-check the powder budget when the feed moves or gets homed (jogging on this tab).
  const tel = status?.controller?.telemetry;
  const feedKey = `${tel?.positions?.["2"]?.toFixed(1) ?? "?"}|${tel?.referenced?.["2"] ?? "?"}`;
  useEffect(() => { if (!running) api.printFeedBudget().then(setBudget).catch(() => setBudget(null)); }, [feedKey]);

  const edit = (patch: Partial<PrintSettings>) => plan && (setPlan({ ...plan, ...patch }), setDirty(true));
  const editOverviewTl = (patch: Partial<typeof overviewTl>) => {
    const next = { ...overviewTl, ...patch };
    setOverviewTl(next);
    saveOverviewTimelapse(typeof localStorage === "undefined" ? null : localStorage, next);
  };
  const editPh = (ph: "thin_precoat" | "printing" | "postcoat", patch: Partial<PrintSettings["printing"]>) => plan && edit({ [ph]: { ...plan[ph], ...patch } } as Partial<PrintSettings>);
  const editAllPhases = (patch: Partial<PrintSettings["printing"]>) => plan && edit({
    thin_precoat: { ...plan.thin_precoat, ...patch },
    printing: { ...plan.printing, ...patch },
    postcoat: { ...plan.postcoat, ...patch },
  } as Partial<PrintSettings>);
  // This form does NOT own the routine-only fields (multipass n_jet_passes, pre_heater_drop_mm) —
  // those live in Routine Parameters. Strip them from every save so configuring never clobbers them.
  const jobPatch = (p: Record<string, unknown>): Record<string, unknown> => { const { n_jet_passes: _a, pre_heater_drop_mm: _b, ...rest } = p; return rest; };
  // Only what changed since the plan was loaded, so a stale copy can't revert a save made elsewhere.
  const changes = (b: PrintSettings | null, p: PrintSettings) => jobPatch(b ? planDiff(b as never, p as never) : (p as unknown as Record<string, unknown>));
  const save = async () => { if (!plan) return; await call("save print_settings", () => api.setPrintSettings(changes(base, plan)).then((r) => { setPlan(r.plan as unknown as PrintSettings); setBase(r.plan as unknown as PrintSettings); setDirty(false); refreshPrime(); return api.printFeedBudget().then(setBudget); })); };
  // Persist unsaved edits when leaving, so a configured print carries through to Priming and status.
  const planRef = useRef<PrintSettings | null>(null); const baseRef = useRef<PrintSettings | null>(null); const dirtyRef = useRef(false); const runningRef = useRef(false);
  useEffect(() => { planRef.current = plan; baseRef.current = base; dirtyRef.current = dirty; runningRef.current = running; }, [plan, base, dirty, running]);
  useEffect(() => () => {
    if (dirtyRef.current && planRef.current && !runningRef.current) {
      api.setPrintSettings(changes(baseRef.current, planRef.current)).catch(() => undefined);
    }
  }, []);

  const reasons = plan ? validate(plan) : [];
  const paper = plan?.paper_mode === true;
  const flow = printFlow({ planValid: !!plan && reasons.length === 0, dirty, prime, paperMode: paper });
  const total = plan ? totalThickness(plan) : 0;
  const layers = plan ? totalLayers(plan) : 0;
  const pct = (mm: number) => `${Math.min(100, (100 * mm) / BUDGET)}%`;
  const thin = plan ? plan.thin_precoat.layer_thickness_mm * plan.thin_precoat.n_layers : 0;
  const pr = plan ? plan.printing.layer_thickness_mm * plan.printing.n_layers : 0;
  const post = plan && plan.postcoat_enabled ? plan.postcoat.layer_thickness_mm * plan.postcoat.n_layers : 0;
  const mismatch = job && plan && plan.printing.n_layers !== job.layer_count;
  const LAYER_HEIGHTS = LAYER_HEIGHTS_MM;
  const meteorOff = plan ? meteorOffWarning(meteor, plan.meteor_control) : null;
  const driveWarnings = meteor?.drive_warnings ?? [];
  const ratioWarnings = plan ? feedRatioWarnings(plan) : [];

  const start = async () => {
    if (!plan) return;
    if (dirty) await save();
    const heat = plan.heater_enabled ? "HEATER ON — fires each printing layer" : "⚠ HEATER OFF — no in-situ heating";
    // Re-read the budget at START: the feed may have moved since this page loaded.
    const b = await api.printFeedBudget().catch(() => null);
    setBudget(b);
    const powder = feedBudgetLine(b);
    // Re-read the primed bed AFTER the save: the save can change the plan it must match.
    const ps = await api.primed().then((r) => r.status ?? null).catch(() => null);
    setPrime(ps);
    const primeOk = ps?.state === "ready";
    const primeRisk = primeOk ? "" : `\n\n⚠ Primed bed: ${ps?.reason ?? "the operator didn't report it"}. Start anyway?`;
    const risk = powder.tone === "ok" ? "" : "\n\n⚠ The powder budget isn't confirmed. Start anyway? A short feed stops the print safely when the powder runs out.";
    const off = meteorOffWarning(meteor, plan.meteor_control);
    const offRisk = (off ? `\n\n⚠ ${off}` : "") + driveWarnings.map((w) => `\n\n⚠ Head voltage: ${w}`).join("")
      + feedRatioWarnings(plan).map((w) => `\n\n⚠ Feed: ${w}`).join("");
    // Paper mode: only the printhead moves over paper — no heater, powder or primed bed to confirm.
    const summary = plan.paper_mode
      ? `PAPER MODE — only the printhead moves\n${plan.printing.n_layers} printing layers · ~${fmtSecs(estimateDurationS(plan, minWait))}${offRisk}`
      : `${heat}\n${layers} layers · ${total.toFixed(1)} mm · ~${fmtSecs(estimateDurationS(plan, minWait))}\npowder · ${powder.text}${risk}${primeRisk}${offRisk}`;
    if (!window.confirm(`Start ${job ? job.name : "the manual print"} on the machine?\n\n${summary}`)) return;
    await call("start", () => api.printStart({ single_step: single, name: name || job?.name || "print", accept_feed_risk: powder.tone !== "ok", accept_prime_risk: !primeOk }).then(onStarted).finally(refreshPrime));
  };

  return (
    <>
      <Board key={ep.epoch} page="print" editing={ep.editing}
        defaults={[["powder"], ["jobmotion", "start"]]}
        items={{
          powder: (
        <div className="card">
          <h3>powder stack</h3>
          {plan ? (
            <>
              <div className="stack compact">
                <div className="scale">{[0, 50, 100, 145].map((mm) => <span key={mm} style={{ bottom: pct(mm) }}>{mm}</span>)}</div>
                <div className="col">
                  <div className={total > plan.feed_end_mm ? "over" : "thin"} style={{ bottom: 0, height: pct(thin) }}>{thin > 0 ? `precoat ${thin.toFixed(1)}` : ""}</div>
                  <div className={total > plan.feed_end_mm ? "over" : "lay"} style={{ bottom: pct(thin), height: pct(pr) }}>{plan.printing.n_layers} × {cleanNum(plan.printing.layer_thickness_mm)}</div>
                  {plan.postcoat_enabled && <div className={total > plan.feed_end_mm ? "over" : "post"} style={{ bottom: pct(thin + pr), height: pct(post) }}>{post > 0 ? `postcoat ${post.toFixed(1)}` : ""}</div>}
                </div>
                <div className="legend" style={{ lineHeight: 1.7, fontSize: 14 }}><b>{total.toFixed(1)} mm</b> of {plan.feed_end_mm}<br /><b>{layers}</b> layers<br />heater <b>{plan.heater_enabled ? `${plan.n_heater_passes}×` : "off"}</b></div>
              </div>
              <div className="fields" style={{ marginTop: 16, maxWidth: "none" }}>
                <span data-tip="Thin precoat layers spread before printing — kept very thin to lay a fresh, level powder bed. Count × thickness (mm). Thick priming precoats now live on the Priming tab.">precoat</span><span className="row"><NumberField value={plan.thin_precoat.n_layers} disabled={running} onChange={(v) => editPh("thin_precoat", { n_layers: v })} style={{ width: 56 }} /> × <NumberField step="0.1" value={plan.thin_precoat.layer_thickness_mm} disabled={running} onChange={(v) => editPh("thin_precoat", { layer_thickness_mm: snapLayerHeightMm(v) })} style={{ width: 72 }} /> mm <span className="hint">(thin precoat — thick precoats now live in Priming)</span></span>
                <span data-tip="Capping layers spread after the last printing layer to bury and protect the finished part. Toggle on, then count × thickness (mm).">postcoat</span><label className="row"><Toggle checked={plan.postcoat_enabled} disabled={running} onChange={(v) => edit({ postcoat_enabled: v })} />{plan.postcoat_enabled && <> · <NumberField value={plan.postcoat.n_layers} disabled={running} onChange={(v) => editPh("postcoat", { n_layers: v })} style={{ width: 56 }} /> × <NumberField step="0.1" value={plan.postcoat.layer_thickness_mm} disabled={running} onChange={(v) => editPh("postcoat", { layer_thickness_mm: snapLayerHeightMm(v) })} style={{ width: 72 }} /> mm</>}</label>
                <span data-tip="Printed layer thickness (mm) — how far the build piston drops before each printing layer. Match the slicer's layer height; the segmented buttons are the common presets.">layer height</span><label className="row">
                  <span className="seg">{LAYER_HEIGHTS.map((h) => <button key={h} type="button" className={`small${Math.abs(plan.printing.layer_thickness_mm - h) < 1e-6 ? " on" : ""}`} aria-pressed={Math.abs(plan.printing.layer_thickness_mm - h) < 1e-6} disabled={running} onClick={() => editPh("printing", { layer_thickness_mm: h })}>{h}</button>)}</span>
                  <input type="number" step="0.1" min="0.1" value={plan.printing.layer_thickness_mm} disabled={running} onChange={(e) => editPh("printing", { layer_thickness_mm: snapLayerHeightMm(num(e.target.value, plan.printing.layer_thickness_mm)) })} style={{ width: 72 }} /> mm{job ? <span className="hint" style={{ marginLeft: 6 }}>slicer: {cleanNum(job.layer_height_mm)} mm</span> : null}
                </label>
                {!job && <><span data-tip="Number of printing layers to run (manual print only — a sliced job sets this from its layer count).">print layers</span><input type="number" value={plan.printing.n_layers} disabled={running} onChange={(e) => editPh("printing", { n_layers: num(e.target.value, plan.printing.n_layers) })} /></>}
                <span data-tip="Fire the IR heater after each printing layer to drive off binder solvent. Set how many heater sweeps per layer.">heater</span><label className="row"><Toggle checked={plan.heater_enabled} disabled={running} onChange={(v) => edit({ heater_enabled: v })} /> <span className="hint">fire the IR heater each printing layer,</span> <input type="number" value={plan.n_heater_passes} disabled={running || !plan.heater_enabled} onChange={(e) => edit({ n_heater_passes: num(e.target.value, plan.n_heater_passes) })} style={{ width: 56 }} /> pass(es)</label>
                <span data-tip="Emit layerwise vision capture marks (pre-jet / post-jet / post-heat) for the camera on the recoater gantry.">layer captures</span><label className="row"><Toggle checked={plan.capture_stages} disabled={running} onChange={(v) => edit({ capture_stages: v })} /> <span className="hint">record the science camera at each layer stage</span></label>
                {plan.capture_stages && (<>
                  <span data-tip="Choose which of the three per-layer stages to photograph. Fewer stages = less disk. At least one must stay on.">capture stages</span>
                  <span className="row" style={{ gap: 10, flexWrap: "wrap" }}>
                    {CAPTURE_STAGES.map((s) => {
                      const on = plan.capture_stages_enabled.includes(s);
                      const soleOn = on && plan.capture_stages_enabled.length === 1; // keep ≥1 selected
                      return (
                        <label key={s} className="row" style={{ gap: 4 }} data-tip={soleOn ? "at least one stage must stay selected" : undefined}>
                          <input type="checkbox" checked={on} disabled={running || soleOn}
                            onChange={() => edit({ capture_stages_enabled: toggleCaptureStage(plan.capture_stages_enabled, s) })} />
                          {CAPTURE_STAGE_LABEL[s]}
                        </label>
                      );
                    })}
                  </span>
                </>)}
                <span data-tip="Capture the wide overview camera on a timer for whole-print playback under Runs.">overview timelapse</span><label className="row"><Toggle checked={overviewTl.enabled} disabled={running} onChange={(v) => editOverviewTl({ enabled: v })} /> <span className="hint">record wide view every</span> <input type="number" min={0.5} max={60} step={0.5} value={overviewTl.intervalS} disabled={running || !overviewTl.enabled} onChange={(e) => editOverviewTl({ intervalS: Number(e.target.value) || 3 })} style={{ width: 64 }} /> <span className="hint">seconds</span></label>
              </div>
              {reasons.length > 0 ? <div className="errline">{reasons.join(" · ")}</div> : <div className="okline">printable</div>}
            </>
          ) : <div className="hint">loading print_settings…</div>}
        </div>
          ),
          jobmotion: job && plan ? (
            <div className="card">
              <h3>job → motion</h3>
              <div className="job-map" style={{ marginTop: 0 }}>
                <span data-tip="Number of printed layers in the selected slicer job. Flagged if it doesn't match the print's layer count.">layers</span><span className={mismatch ? "warnv" : ""}>{job.layer_count}{mismatch ? " ≠ print" : ""}</span>
                <span data-tip="Per-layer thickness the slicer used (informational — the print uses the layer height you set above).">slicer layer height</span><span>{cleanNum(job.layer_height_mm)} mm</span>
                <span data-tip="Total part height from the slicer (layers × slicer layer height).">part height</span><span>{cleanNum(job.height_mm)} mm</span>
                <span data-tip="Part bounding-box footprint on the bed (X × Y, mm).">footprint</span><span>{cleanNum(job.bbox_mm.x)} × {cleanNum(job.bbox_mm.y)} mm</span>
                <span data-tip="What THIS print is set to run: printing layers × layer height. Flagged if it differs from the job.">print_settings</span><span className={mismatch ? "warnv" : ""}>{plan.printing.n_layers} × {cleanNum(plan.printing.layer_thickness_mm)} mm{mismatch ? " ≠ job" : ""}</span>
                <span data-tip="Whether Meteor can fire this job: via the Remote API (connected + complete job) or, without it, whether the layers are staged in the hot folder.">{meteor?.remote_api ? "Meteor (Remote API)" : "MetPrint firing"}</span>{meteor
                  ? <span className={meteor.ready && !meteorOff ? "okv" : "warnv"} data-tip={meteor.detail}>{meteor.ready
                      ? (meteor.remote_api ? `ready · ${meteor.layers_expected} layers · ${plan.meteor_control ? "operator-controlled" : "meteor control off"}` : `ready · ${meteor.layers_expected} layers in the hot folder`)
                      : `not ready · ${meteor.detail}`}</span>
                  : <span className="warnv">firing status unavailable</span>}
                {job.slicer_multipass != null && <>
                  <span data-tip="Multipass factor declared by the slicer when this file was created.">slicer multipass</span>
                  <span className={multipassMismatch(job.slicer_multipass, plan.n_jet_passes) ? "warnv" : ""}>
                    {job.slicer_multipass}× {plan.n_jet_passes !== job.slicer_multipass ? `(print: ${plan.n_jet_passes}×)` : ""}
                  </span>
                </>}
              </div>
              {job.slicer_multipass != null && multipassMismatch(job.slicer_multipass, plan.n_jet_passes) && !mpDismissed && (
                <div className="errline" style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginTop: 8 }}>
                  <span>⚠ This file was created with multipass enabled at {job.slicer_multipass}×, but the print is set to {plan.n_jet_passes}×.</span>
                  <button className="cta sm" disabled={running} onClick={() => call("apply multipass", () => api.setPrintSettings({ n_jet_passes: job.slicer_multipass }).then(() => refresh()))}>Apply {job.slicer_multipass}×</button>
                  <button className="small" onClick={() => setMpDismissed(true)}>dismiss</button>
                </div>
              )}
            </div>
          ) : null,
          start: (
          <div className="card">
            <h3>start</h3>
            {plan ? (
              <>
                {!running && (
                  <ol className="flow-strip" aria-label="configure, prime, start">
                    {flow.steps.map((st, i) => (
                      <li key={st.id} className={st.state} aria-current={st.state === "current" ? "step" : undefined}>
                        <span className="n">{st.state === "done" ? "✓" : i + 1}</span>
                        <div><div className="t">{st.label}</div><div className="sd">{st.note}</div></div>
                      </li>
                    ))}
                  </ol>
                )}
                <div className="est" style={{ gridTemplateColumns: "1fr 1fr" }}><div><div className="l">about</div><div className="v" style={{ fontSize: 26 }}>{fmtSecs(estimateDurationS(plan, minWait))}</div></div><div><div className="l">layers</div><div className="v" style={{ fontSize: 26 }}>{layers}</div></div></div>
                <div className="chk" style={{ margin: "16px 0" }}>
                  <label data-tip="Paper mode: print on paper. Only the printhead gantry moves (no pistons, recoater, feed or heater), only the printing layers run, and no primed bed is needed."><Toggle label="paper (printhead only)" checked={paper} disabled={running} onChange={(v) => edit({ paper_mode: v })} /></label>
                  <label data-tip="Fires the IR heater during the printing layers (after the precoats)."><Toggle label="heater" danger checked={plan.heater_enabled && !paper} disabled={running || paper} onChange={(v) => edit({ heater_enabled: v })} /></label>
                  <label data-tip="Start paused and advance ONE step at a time (debugging)."><input type="checkbox" checked={single} onChange={(e) => setSingle(e.target.checked)} /> single-step</label>
                  <label><input type="checkbox" checked={status?.auto_log ?? true} onChange={(e) => call("auto-log", () => api.setAutoLog(e.target.checked))} /> record</label>
                </div>
                <input type="text" placeholder={job?.name ?? "run name"} value={name} onChange={(e) => setName(e.target.value)} style={{ width: "100%" }} />
                {plan.meteor_control && (() => {
                  const n = (v: string, d: number) => num(v, d);
                  // Label | control grid, units after the box, explanations on their own line (lab 2026-12-15).
                  const grid = { display: "grid", gridTemplateColumns: "minmax(140px, auto) 1fr", columnGap: 14, rowGap: 10, alignItems: "center" } as const;
                  const ctl = { display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" } as const;
                  const sect = { gridColumn: "1 / -1", font: "600 11px var(--font-mono)", letterSpacing: ".09em", textTransform: "uppercase", color: "var(--label)", margin: "6px 0 0" } as const;
                  const note = { gridColumn: "1 / -1", margin: "-2px 0 4px" } as const;
                  const unit = { color: "var(--muted)" } as const;
                  const keepWet = (plan.spit_interval_s ?? 0) > 0;
                  return (
                    <div data-testid="nozzle-spitting" className="mtr-card" style={{ margin: "12px 0", padding: "14px 16px" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12, flexWrap: "wrap", margin: "0 0 10px" }}>
                        <b style={{ font: "600 12px var(--font-mono)", letterSpacing: ".09em", textTransform: "uppercase" }}>Nozzle spitting</b>
                        <span className="hint" style={{ margin: 0 }}>spittoon at {purgePosition(plan).toFixed(1)} mm · set in Meteor › Set spittoon</span>
                      </div>
                      <div style={grid}>
                        <div style={sect}>Prime before a pass</div>
                        <span data-tip="Spits per nozzle in each prime burst, over the spittoon right before the pass. 0 = no prime.">Spits per nozzle</span>
                        <span style={ctl}>
                          <input type="number" min={0} max={65535} value={plan.spit_count} disabled={running} style={{ width: 90 }}
                            onChange={(e) => edit({ spit_count: Math.max(0, Math.min(65535, Math.round(n(e.target.value, plan.spit_count)))) })} />
                          <span style={unit}>×</span>
                          <select aria-label="prime repeats" value={plan.prime_repeats ?? 1} disabled={running}
                            onChange={(e) => edit({ prime_repeats: Number(e.target.value) })}>
                            {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((k) => <option key={k} value={k}>{k}</option>)}
                          </select>
                          <span style={unit}>times</span>
                        </span>
                        <span data-tip="Time between the prime bursts (and after the last one).">Apart</span>
                        <span style={ctl}>
                          <input type="number" min={0} max={30} step={0.05} value={plan.spit_settle_s} disabled={running} style={{ width: 90 }}
                            onChange={(e) => edit({ spit_settle_s: Math.max(0, Math.min(30, n(e.target.value, plan.spit_settle_s))) })} />
                          <span style={unit}>s</span>
                        </span>
                        <span>When</span>
                        <span style={ctl}>
                          <select value={plan.purge_mode} disabled={running} onChange={(e) => edit({ purge_mode: e.target.value })}>
                            <option value="every_pass">every pass</option>
                            <option value="per_layer">every layer</option>
                            <option value="every_n_layers">every N layers</option>
                          </select>
                          {plan.purge_mode === "every_n_layers" && <><span style={unit}>N =</span><input type="number" min={1} value={plan.purge_every_n_layers} disabled={running} style={{ width: 64 }}
                            onChange={(e) => edit({ purge_every_n_layers: Math.max(1, Math.round(n(e.target.value, plan.purge_every_n_layers))) })} /></>}
                        </span>
                        <span data-tip="Hold over the spittoon after priming, before the page is triggered. Usually 0: the nozzles start drying the moment spitting stops.">Then wait</span>
                        <span style={ctl}>
                          <input type="number" min={0} max={60} step={0.5} value={plan.purge_dwell_s} disabled={running} style={{ width: 90 }}
                            onChange={(e) => edit({ purge_dwell_s: Math.max(0, Math.min(60, n(e.target.value, plan.purge_dwell_s))) })} />
                          <span style={unit}>s before printing</span>
                        </span>
                        {plan.purge_dwell_s > 0 && <div className="hint" style={note}>The nozzles sit idle for {plan.purge_dwell_s} s before the pass; 0 is usually best.</div>}

                        <div style={sect}>Keep wet between layers</div>
                        <span data-tip="While the head waits over the spittoon between layers, spit this many per nozzle each time.">Spits per nozzle</span>
                        <span style={ctl}>
                          <input type="number" min={0} max={65535} value={plan.interlayer_spit_count ?? 1500} disabled={running} style={{ width: 90 }}
                            onChange={(e) => edit({ interlayer_spit_count: Math.max(0, Math.min(65535, Math.round(n(e.target.value, plan.interlayer_spit_count ?? 1500)))) })} />
                        </span>
                        <span>Every</span>
                        <span style={ctl}>
                          <input type="number" min={0} max={60} step={0.5} value={plan.spit_interval_s ?? 0} disabled={running} style={{ width: 90 }}
                            onChange={(e) => edit({ spit_interval_s: Math.max(0, Math.min(60, n(e.target.value, plan.spit_interval_s ?? 0))) })} />
                          <span style={unit}>s</span>
                        </span>
                        <div className="hint" style={note}>{keepWet ? "The head waits over the spittoon between layers and spits until the next page is armed." : "Off (0 s)."}</div>
                      </div>
                    </div>
                  );
                })()}
                {!running && paper && <div className="hint" data-testid="paper-mode-note">Paper mode · only the printhead moves · {plan.printing.n_layers} printing layer{plan.printing.n_layers === 1 ? "" : "s"}, no precoats, no powder</div>}
                {!running && !paper && (() => { const l = feedBudgetLine(budget); return <div className={BUDGET_LINE_CLASS[l.tone]} data-tip="Feed powder this print consumes (feed per layer × layers) vs. the powder column in the feed piston now.">powder · {l.text}</div>; })()}
                {plan?.bed_layout === "flipped" && <div className="warnline flipped-badge" data-tip="Bed layout is flipped (Routine parameters › bed layout): the left cylinder builds, the middle one feeds, the recoater spreads right to left.">FLIPPED BED — build on motor 2 (left cylinder)</div>}
                {!running && ratioWarnings.map((w) => <div key={w} className="warnline" data-tip="Each layer the feed must supply clearly more powder than the build drops: at 1:1 the blade's carry-over leaves the build short.">feed · {w}</div>)}
                {!running && flow.startMode !== "go" && flow.steps[1].state === "current" && (
                  <div className={flow.startMode === "blocked" ? "errline" : "warnline"} style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <span>{flow.startMode === "blocked" ? "⚠ " : ""}{flow.steps[1].note}</span>
                    <button className="cta sm" onClick={async () => { if (dirty) await save(); window.location.hash = "priming"; }}>{prime?.state === "none" ? "Prime the bed →" : "Re-prime →"}</button>
                  </div>
                )}
                {!running && driveWarnings.map((w) => (
                  <div key={w} className="errline" data-testid="drive-voltage-warning" data-tip="Each ASIC's drive voltage is the head voltage plus its row offset and trim. The Xaar Aquinox manual says it must never exceed 29 V. Lower it on the Meteor page (Waveforms) or in MetIndustrial Setup, then save.">
                    ⚠ Head voltage: {w}
                  </div>
                ))}
                {!running && meteorOff && (
                  <div className="warnline" data-testid="meteor-off-warning" style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <span>⚠ {meteorOff}</span>
                    <button className="cta sm" onClick={() => edit({ meteor_control: true })}>Turn on Meteor control</button>
                  </div>
                )}
                <div className="actions one tight">
                  <button className="cta primary" disabled={!gates.controllable || running || flow.startMode === "blocked"} onClick={start}>{flow.startMode === "override" ? "START ANYWAY…" : "START PRINT"}</button>
                  {dirty && <button className="cta" disabled={running} onClick={save}>SAVE CHANGES</button>}
                </div>
                {!gates.controllable && <div className="lock">{gates.connected ? "read-only · take control from the connection pill" : "connect a controller to start"}</div>}
              </>
            ) : <div className="hint">loading…</div>}
          </div>
          ),
        }} />

      <details className="rp-drawer">
        <summary>print_settings · speeds and positions</summary>
        <div className="body">
          {plan ? (
            <div className="fields adv" style={{ marginTop: 0 }}>
              <span className="grp">pistons</span>
              <span data-tip="Build & feed piston speed for layer moves (drop + advance), mm/s.">piston speed</span><span className="row"><input type="number" step="0.1" value={plan.printing.part_speed} disabled={running} onChange={(e) => { const s = num(e.target.value, plan.printing.part_speed); editAllPhases({ part_speed: s, feed_speed: s }); }} /> mm/s</span>
              <span data-tip="Build & feed piston acceleration, mm/s².">piston accel</span><span className="row"><input type="number" value={plan.printing.part_accel} disabled={running} onChange={(e) => { const a = num(e.target.value, plan.printing.part_accel); editAllPhases({ part_accel: a, feed_accel: a }); }} /> mm/s²</span>
              <span data-tip="Fast feed-piston speed for non-metering repositioning moves, mm/s.">feed fast speed</span><span className="row"><input type="number" value={plan.feed_fast_speed} disabled={running} onChange={(e) => edit({ feed_fast_speed: num(e.target.value, plan.feed_fast_speed) })} /> mm/s</span>
              <span data-tip="Fast feed-piston repositioning acceleration, mm/s².">feed fast accel</span><span className="row"><input type="number" value={plan.feed_fast_accel} disabled={running} onChange={(e) => edit({ feed_fast_accel: num(e.target.value, plan.feed_fast_accel) })} /> mm/s²</span>
              <span data-tip="Top of the primed feed powder column; feed advances start here and drop down, mm.">feed end</span><span className="row"><input type="number" value={plan.feed_end_mm} disabled={running} onChange={(e) => edit({ feed_end_mm: num(e.target.value, plan.feed_end_mm) })} /> mm</span>
              <span data-tip="Deepest build-piston drop = spill-safe max depth; the part's final position, mm.">part max</span><span className="row"><input type="number" value={plan.part_max_mm} disabled={running} onChange={(e) => edit({ part_max_mm: num(e.target.value, plan.part_max_mm) })} /> mm</span>
              <span data-tip="Build-piston anti-backlash: overshoot each layer drop DOWN by this much then return UP to the target, so the drop is approached one-sided and lost-motion is taken up. Backlash varies per cylinder — measure it in Settings → Pistons → Calibrate backlash. A clean sweep on the current cylinder found ~0. 0 = off (single V1.py move).">build backlash</span><span className="row"><input type="number" step="0.05" value={plan.build_backlash_mm} disabled={running} onChange={(e) => edit({ build_backlash_mm: num(e.target.value, plan.build_backlash_mm) })} /> mm</span>
              <span data-tip="Absolute layer height (opt-in fix). Positions the build piston by ABSOLUTE move to the primed datum + cumulative commanded height each layer (instead of stacking relative drops), so per-layer error can't accumulate and the post-heat capture rides the corrected plane. Turn OFF to instantly revert to the classic relative motion if anything looks wrong at the machine.">absolute height</span><label className="row"><Toggle checked={plan.absolute_layer_seat} disabled={running} onChange={(v) => edit({ absolute_layer_seat: v })} /> <span className="hint">re-seat to the absolute target each layer (no drift)</span></label>
              <span data-tip="Overlap moves: the printhead starts its pass while the recoater is still returning home from the spread, instead of waiting for it. Faster per layer. While on, the feed clearance drop is skipped (it has to wait for the spread to finish), so the heads may pass over the feed powder.">overlap moves</span><label className="row"><Toggle checked={plan.jet_trails_spread} disabled={running} onChange={(v) => edit({ jet_trails_spread: v })} /> <span className="hint">jet trails the spread (skips feed clearance)</span></label>

              <span className="grp">recoater</span>
              <span data-tip="Recoater gantry speed while spreading a layer, mm/s.">recoater speed</span><span className="row"><input type="number" value={plan.printing.recoater_speed} disabled={running} onChange={(e) => editAllPhases({ recoater_speed: num(e.target.value, plan.printing.recoater_speed) })} /> mm/s</span>
              <span data-tip="Recoater gantry acceleration, mm/s².">recoater accel</span><span className="row"><input type="number" value={plan.printing.recoater_accel} disabled={running} onChange={(e) => editAllPhases({ recoater_accel: num(e.target.value, plan.printing.recoater_accel) })} /> mm/s²</span>
              <span data-tip="Recoater parked / home position, mm.">recoater home</span><span className="row"><input type="number" value={plan.recoater_home_mm} disabled={running} onChange={(e) => edit({ recoater_home_mm: num(e.target.value, plan.recoater_home_mm) })} /> mm</span>
              <span data-tip="Where the recoater returns to after a precoat/postcoat spread, mm.">recoater return</span><span className="row"><input type="number" value={plan.recoater_return_mm} disabled={running} onChange={(e) => edit({ recoater_return_mm: num(e.target.value, plan.recoater_return_mm) })} /> mm</span>
              <span data-tip="Far end the recoater travels to when spreading a layer, mm.">recoater end</span><span className="row"><input type="number" value={plan.recoater_end_mm} disabled={running} onChange={(e) => edit({ recoater_end_mm: num(e.target.value, plan.recoater_end_mm) })} /> mm</span>

              <span className="grp">printhead</span>
              <span data-tip="Printhead gantry speed during jet passes, mm/s.">printhead speed</span><span className="row"><input type="number" value={plan.printing.printhead_speed} disabled={running} onChange={(e) => editAllPhases({ printhead_speed: num(e.target.value, plan.printing.printhead_speed) })} /> mm/s</span>
              <span data-tip="Printhead gantry acceleration, mm/s².">printhead accel</span><span className="row"><input type="number" value={plan.printing.printhead_accel} disabled={running} onChange={(e) => editAllPhases({ printhead_accel: num(e.target.value, plan.printing.printhead_accel) })} /> mm/s²</span>
              <span data-tip="Printhead home position, mm.">printhead home</span><span className="row"><input type="number" value={plan.printhead_home_mm} disabled={running} onChange={(e) => edit({ printhead_home_mm: num(e.target.value, plan.printhead_home_mm) })} /> mm</span>
              <span data-tip="Reference position where the printhead dwells for a nozzle purge (unless a purge position is set), mm.">printhead start</span><span className="row"><input type="number" value={plan.printhead_start_mm} disabled={running} onChange={(e) => edit({ printhead_start_mm: num(e.target.value, plan.printhead_start_mm) })} /> mm</span>
              <span data-tip="Printhead return position between multipass passes; it only homes on the last pass, mm.">printhead multipass return</span><span className="row"><input type="number" value={plan.printhead_multipass_return_mm} disabled={running} onChange={(e) => edit({ printhead_multipass_return_mm: num(e.target.value, plan.printhead_multipass_return_mm) })} /> mm</span>
              <span data-tip="Far end of the printhead jet pass, mm.">printhead end</span><span className="row"><input type="number" value={plan.printhead_end_mm} disabled={running} onChange={(e) => edit({ printhead_end_mm: num(e.target.value, plan.printhead_end_mm) })} /> mm</span>
              <span data-tip="Where NOZZLE MAINTENANCE parks the printhead during a print (reachable for cleaning), mm.">maintenance position</span><span className="row"><input type="number" value={plan.maintenance_position_mm ?? 250} disabled={running} onChange={(e) => edit({ maintenance_position_mm: num(e.target.value, plan.maintenance_position_mm ?? 250) })} /> mm</span>
              <span data-tip="Absolute printhead position of the spittoon (spits + nozzle-purge dwell). Blank = use the printhead start, mm. Below the printhead home (5 mm) the home is used: the head never reaches 0 mm mid-print.">purge position</span><span className="row"><input type="number" value={plan.purge_position_mm ?? ""} placeholder="printhead start" disabled={running} onChange={(e) => edit({ purge_position_mm: e.target.value === "" ? null : num(e.target.value, plan.purge_position_mm ?? 0) })} /> mm</span>

              <span className="grp">meteor (printhead control)</span>
              <span data-tip="Drive Meteor over its Remote API: queue this job at start, spit at the purge position (= spittoon) on the purge schedule, trigger each layer's page, and CONFIRM it printed before the next recoat (a missed page faults the print instead of shifting every later layer). A job with several pages per layer prints one per jet pass, so jet passes must match it. Needs vpi-serve --meteor-host. Off = MetPrint fires from the hot folder on its own.">meteor control</span><label className="row"><Toggle checked={plan.meteor_control} disabled={running} onChange={(v) => edit({ meteor_control: v })} /> <span className="hint">{meteor?.remote_api ? "Remote API connected" : "operator has no Meteor connection"}</span></label>
              {plan.meteor_control && <>
                <span data-tip="How each pass's page is triggered. PD sensor = Meteor's product-detect input. Software PD = VPI fires the product detect itself with the printhead stopped at the PD park, so every pass is counted on the encoder from one known position; no sensor involved. The trigger is refused if the printhead isn't within 0.25 mm of the park.">page trigger</span><span className="row"><select value={plan.meteor_trigger} disabled={running} onChange={(e) => edit({ meteor_trigger: e.target.value })}><option value="external">PD sensor</option><option value="force_pd">software PD at the park (no sensor)</option></select></span>
                {plan.meteor_trigger === "force_pd" && <>
                  <span data-tip="Where the printhead stops for every software product detect. The image is counted on the encoder from here, so it must be before the cylinder. Blank = the printhead start, mm.">PD park</span><span className="row"><input type="number" value={plan.pd_park_mm ?? ""} placeholder={`${plan.printhead_start_mm} (start)`} disabled={running} onChange={(e) => edit({ pd_park_mm: e.target.value === "" ? null : num(e.target.value, plan.pd_park_mm ?? plan.printhead_start_mm) })} /> mm</span>
                </>}
                <span data-tip="Fires per nozzle at each purge window (purge schedule above; the purge position is the spittoon). The spit is refused unless the printhead is stopped over the spittoon. 0 = no automatic spit.">spit count</span><span className="row"><input type="number" min={0} max={65535} value={plan.spit_count} disabled={running} onChange={(e) => edit({ spit_count: Math.max(0, Math.min(65535, Math.round(num(e.target.value, plan.spit_count)))) })} /> fires</span>
                <span data-tip="Hold over the spittoon after a spit (a spit takes count ÷ spit frequency; 200 at 9 kHz ≈ 22 ms), s.">spit settle</span><span className="row"><input type="number" step="0.05" value={plan.spit_settle_s} disabled={running} onChange={(e) => edit({ spit_settle_s: num(e.target.value, plan.spit_settle_s) })} /> s</span>
                <span data-tip="EXPERIMENTAL — check on paper first. With an even number of jet passes, jet every second page on the way BACK instead of an empty return plus another outbound stroke. Meteor is started bidirectional for the job (its own Reverse pass X adjust applies). The reverse page is triggered by a software PD while stopped at the far end, or not at all (Meteor continues from the forward pass) — which one your Meteor needs is what the paper test shows.">page 2 on return</span><span className="row"><Toggle checked={plan.return_pass_jetting === true} disabled={running} onChange={(v) => edit({ return_pass_jetting: v })} />{plan.return_pass_jetting && <><select value={plan.return_pass_trigger ?? "force_pd_far"} disabled={running} onChange={(e) => edit({ return_pass_trigger: e.target.value })}><option value="force_pd_far">software PD at the far end</option><option value="none">no trigger (continue)</option></select><span className="hint" style={{ margin: 0 }}>experimental · paper first</span></>}</span>
                <span data-tip="After each jet pass the page must report Printed within this time, else the print FAULTs before the next recoat, s.">page confirm timeout</span><span className="row"><input type="number" value={plan.meteor_confirm_timeout_s} disabled={running} onChange={(e) => edit({ meteor_confirm_timeout_s: num(e.target.value, plan.meteor_confirm_timeout_s) })} /> s</span>
              </>}

              <span className="grp">heater &amp; timing</span>
              <span data-tip="IR heater gantry sweep speed, mm/s.">heater speed</span><span className="row"><input type="number" value={plan.heater_speed} disabled={running} onChange={(e) => edit({ heater_speed: num(e.target.value, plan.heater_speed) })} /> mm/s</span>
              <span data-tip="IR heater gantry acceleration, mm/s².">heater accel</span><span className="row"><input type="number" value={plan.heater_accel} disabled={running} onChange={(e) => edit({ heater_accel: num(e.target.value, plan.heater_accel) })} /> mm/s²</span>
              <span data-tip="IR heater home position, mm.">heater home</span><span className="row"><input type="number" value={plan.heater_home_mm} disabled={running} onChange={(e) => edit({ heater_home_mm: num(e.target.value, plan.heater_home_mm) })} /> mm</span>
              <span data-tip="Where the IR heater sweep begins, mm.">heater start</span><span className="row"><input type="number" value={plan.heater_start_mm} disabled={running} onChange={(e) => edit({ heater_start_mm: num(e.target.value, plan.heater_start_mm) })} /> mm</span>
              <span data-tip="Where the IR heater sweep ends, mm.">heater end</span><span className="row"><input type="number" value={plan.heater_end_mm} disabled={running} onChange={(e) => edit({ heater_end_mm: num(e.target.value, plan.heater_end_mm) })} /> mm</span>
              <span data-tip="Dwell after the feed-piston move before the recoater spreads, s.">settle</span><span className="row"><input type="number" step="0.1" value={plan.settle_s} disabled={running} onChange={(e) => edit({ settle_s: num(e.target.value, plan.settle_s) })} /> s</span>
            </div>
          ) : <div className="hint">loading…</div>}
        </div>
      </details>
    </>
  );
}
