import { primingForLayout } from "../../lib/priming_page.ts";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../lib/api.ts";
import { fmtMmAuto, gantryJogLabels, type Gates } from "../../lib/format.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { fillDepthMm, cavityFillPct, thickPrecoatFeedMm, FEED_TRAVEL_MM, type FillSource } from "../../lib/powder.ts";
import { WALKTHROUGH_STEPS, stepHeading } from "../../lib/walkthrough.ts";
import { autoPhases, axisCell, powderAlert, primingBudget, primingStatusLine, recoaterClear, stepMoves, stepResults, type StepMove } from "../../lib/priming_page.ts";
import type { PrimeStatus } from "../../lib/print_flow.ts";
import { PrimingFields, usePriming } from "../PrimingPanel.tsx";
import type { Call } from "./types.ts";
import { QuickActions } from "../QuickActions.tsx";

/** Priming tab (layout: design/2026-12-10-priming/mockup.html). Top to bottom:
 *  1. a live strip — feed powder (have vs need), the three axes, the primed bed, the macro state
 *     with its Resume / Capture / Abort — and, only when the feed is verified short, a red alert
 *     that jumps to the step that fixes it;
 *  2. the six walkthrough steps as tiles across the top, each with its live result;
 *  3. the current step (one move per row: what it does · where the axis is · target · Run, with
 *     Back/Next inside the card) beside the parameters, the automatic routine and the primed bed.
 *  "Automatic" swaps the step tiles + card for the RUN PRIMING routine, phase by phase. */
const STEP_INTRO: Record<string, string> = {
  amount: "How much powder the feed cavity must hold: the print's feed, the thick precoats' feed and a margin.",
  "build-up": "Raise the build (part) piston to the top so the recoater can spread over it.",
  "open-feed": "First move the recoater past the feed, so it never crosses poured powder, then lower the feed piston to open a powder cavity of the depth you set.",
  load: "Pour powder into the open feed cavity until it is full and level with the bed. The recoater is already past the feed (Open feed cavity moved it), so no move crosses the powder. No other motor moves here.",
  level: "Each thick precoat runs these three moves in order; the build piston stays fixed. Change the feed per coat as the bed fills, and repeat until the bed is even.",
  finish: "When the bed is evenly primed, capture the primed piston positions. The Print tab starts from them — for this plan only.",
};
const MOVE_SUB: Record<string, string> = {
  part_top_mm: "absolute move",
  settle_drop_mm: "absolute · top + drop · loads it downward",
  feed_cavity_mm: "absolute move · deeper = more powder",
  level_recoat_start_mm: "past the feed",
  thick_feed_mm: "relative · per coat",
  level_recoat_end_mm: "absolute move",
};
const LEVEL_STEP = WALKTHROUGH_STEPS.findIndex((w) => w.id === "level");
const OPEN_FEED_STEP = WALKTHROUGH_STEPS.findIndex((w) => w.id === "open-feed");
const AXIS_NAME: Record<number, string> = { 1: "build", 2: "feed", 4: "recoater" };

export function PrimingView({ status, gates, call, onJob, onPrint }: { status: StatusPayload | null; gates: Gates; call: Call; onJob: () => void; onPrint: () => void }) {
  const { p, s, invalid, edit, setEdit, save, setParam } = usePriming(call);
  const ok = gates.controllable && !gates.printActive;
  const r = status?.print ?? null;

  const [step, setStep] = useState(() => {
    const raw = typeof location !== "undefined" ? new URLSearchParams(location.search).get("step") : null;
    const q = raw === null || raw === "" ? NaN : Number(raw); // Number(null)===0 trap
    return Number.isInteger(q) && q >= 0 && q < WALKTHROUGH_STEPS.length ? q : 0; // capture/deep-link aid
  });
  const [mode, setMode] = useState<"steps" | "auto">("steps");
  const cur = WALKTHROUGH_STEPS[step];

  const [source, setSource] = useState<FillSource>("job");
  const [marginMm, setMarginMm] = useState("5");
  const [nLayers, setNLayers] = useState("");
  const [layerThicknessMm, setLayerThicknessMm] = useState("");
  const [manualDepthMm, setManualDepthMm] = useState("");
  const [feedDemandMm, setFeedDemandMm] = useState<number | null>(null); // the print's feed consumption
  const [feedMaxMm, setFeedMaxMm] = useState<number | null>(null);
  const [planLayout, setPlanLayout] = useState<Record<string, unknown> | null>(null); // bed layout + flipped spread positions // feed travel cap (~84 mm); tall jobs refill mid-print
  const [primed, setPrimed] = useState<{ part_mm: number; feed_mm: number; captured_at: number } | null>(null);
  const [primeStatus, setPrimeStatus] = useState<PrimeStatus | null>(null);
  const [targets, setTargets] = useState<Record<string, string>>({}); // inline target edits, by setting key
  const [jogStep, setJogStep] = useState("20"); // recoater jog step (mm) for the leveling step
  const [feedAmt, setFeedAmt] = useState(""); // per-coat feed amount (mm); blank = saved default
  const [rcSpeed, setRcSpeed] = useState("");
  const [rcAccel, setRcAccel] = useState("");
  const am4 = status?.axis_motion?.["4"]; // recoater current max speed/accel

  useEffect(() => {
    let live = true;
    api.printSettings().then((x) => { if (!live) return; setFeedDemandMm(x.feed_demand_mm ?? null); const fm = x.plan?.feed_piston_max_mm; setFeedMaxMm(typeof fm === "number" ? fm : null); setPlanLayout(x.plan ?? null); }).catch(() => {});
    return () => { live = false; };
  }, [status?.job?.path]);
  const loadPrimed = () => api.primed().then((x) => { setPrimed(x.primed); setPrimeStatus(x.status ?? null); }).catch(() => {});
  useEffect(() => { loadPrimed(); }, []);

  const n = (v: string) => { const x = Number(v); return Number.isFinite(x) ? x : 0; };
  const target = (k: string): number | null => (s ? s[k] ?? null : null);
  const thickFeedMm = thickPrecoatFeedMm(target("n_thick_precoats"), target("thick_feed_mm"), target("settle_drop_mm"));
  const depth = fillDepthMm({ source, feedDemandMm: feedDemandMm ?? 0, thickPrecoatFeedMm: thickFeedMm, nLayers: n(nLayers), layerThicknessMm: n(layerThicknessMm), manualDepthMm: n(manualDepthMm), marginMm: n(marginMm), feedTravelMm: feedMaxMm ?? undefined });
  const pct = cavityFillPct(depth, feedMaxMm ?? undefined);
  const fmt = (mm: number | null) => fmtMmAuto(mm);

  // live: positions (trusted only once homed), the powder budget, the one macro status line
  const tel = status?.controller?.telemetry;
  // The automatic routine still has to supply the precoats, so only the step walkthrough past them
  // narrows the need to the print alone.
  const afterPrecoats = mode === "steps" && step >= LEVEL_STEP;
  const posOf = (axis: number): number | null => tel?.positions?.[String(axis)] ?? null;
  // Flipped bed: motor 2 builds, motor 1 feeds, the recoater spreads between the flipped positions.
  const lay = primingForLayout(s, planLayout);
  const refOf = (axis: number): boolean | null => (tel?.referenced ? tel.referenced[String(axis)] === true : null);
  const budget = primingBudget({
    feedDemandMm, thickFeedMm, marginMm: n(marginMm),
    feedPosMm: posOf(lay.feed), feedReferenced: refOf(lay.feed) === true,
    afterPrecoats,
  });
  const alert = powderAlert(budget, afterPrecoats);
  const results = stepResults({
    s: lay.s, budget, pos: { part: posOf(lay.build), feed: posOf(lay.feed), recoater: posOf(4) },
    referenced: { part: refOf(lay.build) === true, feed: refOf(lay.feed) === true, recoater: refOf(4) === true }, prime: primeStatus,
  });
  // Pouring is only safe once the recoater is verified past the feed (it moves in Open feed cavity).
  const rc = recoaterClear({ start: lay.s?.level_recoat_start_mm ?? null, pos: posOf(4), referenced: refOf(4) === true });
  const barPct = (mm: number | null) => (mm == null ? 0 : Math.min(100, (100 * mm) / FEED_TRAVEL_MM));
  const line = primingStatusLine(r, gates.connected);
  // The state cell only when it says something: plain "ready" stays out of the crowded strip.
  const showState = line.text !== "ready" || line.actions.length > 0;
  const capture = () => call("capture primed", () => api.primedCapture().then((x) => { setPrimed(x.primed); setPrimeStatus(x.status ?? null); }));
  const runPriming = () => {
    if (window.confirm("Run the full priming routine automatically? It positions the pistons, PAUSES for you to load powder, then levels. Pistons are never homed.")) call("run priming", api.primingRun);
  };
  const go = (i: number) => { setMode("steps"); setStep(i); };

  const num = (v: string, set: (s: string) => void) => (
    <input type="number" inputMode="decimal" value={v} onChange={(e) => set(e.target.value)} />
  );
  const srcBtn = (value: FillSource, label: string) => (
    <button className={`small${source === value ? " on" : ""}`} aria-pressed={source === value} onClick={() => setSource(value)}>{label}</button>
  );
  const next = () => setStep((x) => Math.min(WALKTHROUGH_STEPS.length - 1, x + 1));
  const feedOverride = n(feedAmt) > 0 ? n(feedAmt) : null;

  // One move per row: number · what it does (and where that axis is now) · target · Run.
  const moveRow = (m: StepMove) => {
    const isFeedCoat = m.key === "thick_feed_mm";
    const shown = isFeedCoat ? feedAmt : (targets[m.key] ?? (m.value == null ? "" : String(m.value)));
    // The target the operator typed (absolute moves) stays in the field — it is exactly what Run
    // moves to (WYSIWYG) and it is saved to the priming settings on blur/Enter. Never cleared on
    // blur: clicking Run blurs first, and a cleared edit would let the click run the OLD target.
    const edited = !isFeedCoat && targets[m.key] !== undefined && targets[m.key] !== "" && Number.isFinite(Number(targets[m.key]))
      ? Number(targets[m.key]) : null;
    const commit = () => { if (edited != null && edited !== target(m.key)) setParam({ [m.key]: edited }, `set ${m.key}`); };
    const runValue = edited ?? m.value;
    const now = axisCell(posOf(m.axis), refOf(m.axis));
    return (
      <div className="pr-mv" key={m.n}>
        <span className="no">{m.n}</span>
        <div className="l">
          <b>{m.label}</b>
          <span>{MOVE_SUB[m.key] ?? ""}</span>
          <span className={`now ${now.tone}`}>{m.axis === lay.build ? "build" : m.axis === lay.feed ? "feed" : AXIS_NAME[m.axis]} now {now.value}{now.tone ? ` · ${now.sub}` : ""}</span>
        </div>
        <span className="tgt">
          <input type="number" inputMode="decimal" aria-label={`${m.label} (mm)`}
            value={shown} placeholder={isFeedCoat && target("thick_feed_mm") != null ? String(target("thick_feed_mm")) : "mm"}
            onChange={(e) => (isFeedCoat ? setFeedAmt(e.target.value) : setTargets((t) => ({ ...t, [m.key]: e.target.value })))}
            onBlur={() => { if (!isFeedCoat) commit(); }} onKeyDown={(e) => { if (e.key === "Enter" && !isFeedCoat) commit(); }} />
          mm
        </span>
        <span className="go">
          {isFeedCoat && <button className="cta" disabled={!ok || m.value == null} title="Lower the feed piston by the amount shown (retract)." onClick={() => call("lower feed", () => api.move(2, "rel", -(m.value as number)))}>▼ down</button>}
          <button className="cta primary" disabled={!ok || runValue == null}
            title={edited != null ? "saves this target, then runs the move" : undefined}
            onClick={() => { if (edited != null) commit(); call(m.label, () => api.move(m.axis, m.mode, runValue as number)); }}>
            {isFeedCoat ? "▲ supply" : "Run"}
          </button>
        </span>
      </div>
    );
  };
  const moves = stepMoves(cur.id, lay.s, feedOverride, lay);
  const action = (no: number, title: string, sub: string, btn: ReactNode) => (
    <div className="pr-mv" key={title}><span className="no">{no}</span><div className="l"><b>{title}</b><span>{sub}</span></div><span /><span className="go">{btn}</span></div>
  );

  const stat = (k: string, c: { value: string; sub: string; tone: string; tip: string }) => (
    <div className="mtr-stat" title={c.tip || undefined}><span className="k">{k}</span><span className={`v ${c.tone === "warn" ? "warnv" : ""}`}>{c.value}<small>{c.sub}</small></span></div>
  );

  return (
    <div className="view fixed-page priming-view">
      <QuickActions gates={gates} call={call} status={status} />
      <div className="pr-head">
        <h2>Priming</h2>
        <span className="pr-job">
          {status?.job ? <>for job <b>{status.job.name}</b></> : <>no job selected — <button className="linklike" onClick={onJob}>pick one on Job</button></>}
        </span>
        <span className="pr-mode" role="tablist" aria-label="priming mode">
          <button role="tab" aria-selected={mode === "steps"} className={mode === "steps" ? "on" : ""} onClick={() => setMode("steps")}>Step by step</button>
          <button role="tab" aria-selected={mode === "auto"} className={mode === "auto" ? "on" : ""} onClick={() => setMode("auto")}>Automatic</button>
        </span>
      </div>

      {/* 1. live strip */}
      <div className={`mtr-strip pr-strip${showState ? "" : " no-state"}`}>
        <div className="mtr-stat pr-powder" data-tip="Feed powder needed vs. the powder column in the feed piston now (its depth below flush). Before the thick precoats the need includes their feed and your margin.">
          <span className="k">Feed powder</span>
          <div className="bar"><i className={`b-${budget.tone}`} style={{ width: `${barPct(budget.haveMm)}%` }} />{budget.needMm != null && <span className="need-mark" style={{ left: `${barPct(budget.needMm)}%` }} />}</div>
          <span className={`v tone-${budget.tone}`} title={budget.text}>{budget.haveMm != null ? `${fmtMmAuto(budget.haveMm, 1)} in the feed` : "not verified"}<small>{budget.needMm != null ? `│ need ${fmtMmAuto(budget.needMm, 1)}` : "need unknown"}</small></span>
        </div>
        {stat(lay.feed === 1 ? "Feed piston (motor 1)" : "Feed piston", axisCell(posOf(lay.feed), refOf(lay.feed)))}
        {stat(lay.build === 2 ? "Build piston (motor 2)" : "Build piston", axisCell(posOf(lay.build), refOf(lay.build)))}
        {stat("Recoater", axisCell(posOf(4), refOf(4)))}
        {showState && <div className={`mtr-actions pr-state tone-${line.tone}`} role="status" title={line.tip}>
          <span className="txt">{line.text}</span>
          {line.actions.includes("resume") && <button className="small" disabled={!gates.connected} onClick={() => call("resume priming", api.printResume)}>Resume</button>}
          {line.actions.includes("capture") && <button className="small primary" disabled={!gates.controllable} onClick={() => { capture().then(() => go(WALKTHROUGH_STEPS.length - 1)); }}>Capture primed bed</button>}
          {line.actions.includes("abort") && <button className="small" disabled={!gates.connected} onClick={() => call("abort", api.printAbort)}>Abort</button>}
        </div>}
      </div>
      {alert && (
        <div className="pr-alert" role="alert">
          <b>Not enough powder</b>
          <span>{alert.text}</span>
          {step !== OPEN_FEED_STEP && <button className="small" onClick={() => go(OPEN_FEED_STEP)}>Go to Open feed cavity</button>}
        </div>
      )}

      {/* 2. the steps, with live results */}
      {mode === "steps" && (
        <ol className="pr-steps" aria-label="priming walkthrough steps">
          {WALKTHROUGH_STEPS.map((w, i) => (
            <li key={w.id}>
              <button className={`${i === step ? "on" : ""} tone-${results[i].tone}`} aria-current={i === step ? "step" : undefined} title={results[i].text} onClick={() => go(i)}>
                <span className="n"><i>{results[i].tone === "ok" && i !== step ? "✓" : i + 1}</i>step {i + 1}</span>
                <span className="t">{w.title}</span>
                <span className="r">{results[i].text}</span>
              </button>
            </li>
          ))}
        </ol>
      )}

      {/* 3. current step (or the automatic routine) + side */}
      <div className="pr-body">
        <div className="card pr-main">
          {mode === "auto" ? (
            <>
              <h3>Automatic priming <span>the whole routine in one go</span></h3>
              <p className="pr-sub">Uses the parameters beside this. It stops once, for you to pour powder, and waits for Resume. Pistons are never homed.</p>
              <ol className="pr-phases">
                {autoPhases(lay.s).map((ph, i) => <li key={i} className={ph.pause ? "pause" : ""}><i>{ph.pause ? "Ⅱ" : i + 1 - (i > 3 ? 1 : 0)}</i><span>{ph.text}</span></li>)}
              </ol>
              <div className="pr-nav">
                <button className="cta primary" disabled={!ok || invalid} onClick={runPriming}>Run priming…</button>
                <button className="cta danger" disabled={!gates.connected} onClick={() => call("abort", api.printAbort)}>Abort</button>
                <span className="pos">{line.text}</span>
              </div>
            </>
          ) : (
            <>
              <h3>{stepHeading(step)}</h3>
              <p className="pr-sub">{STEP_INTRO[cur.id]}</p>

              {cur.id === "amount" && (
                <>
                  <div className="pr-from">calculate from <span className="seg">{srcBtn("job", "paired to job")}{srcBtn("layers", "layers × feed")}{srcBtn("depth", "depth (mm)")}</span></div>
                  <div className="pr-sum">
                    {source === "job" && <>
                      <span className="lbl" data-tip="Feed the print consumes: feed advance per layer × layers (thin precoats + printing + postcoat if on). The feed rises more than the build drops each layer.">{status?.job ? "The job's feed" : "The print's feed (current settings)"}</span><span /><span className="val">{fmt(feedDemandMm)}</span>
                      <span className="lbl" data-tip="Priming spends this before the print: thick precoats × feed per precoat, plus the settle drop (the first coat refills it).">Thick precoats</span><span className="lbl small">{target("n_thick_precoats") ?? "—"} × {fmt(target("thick_feed_mm"))}{(target("settle_drop_mm") ?? 0) > 0 ? ` + ${fmt(target("settle_drop_mm"))} drop` : ""}</span><span className="val">{fmt(thickFeedMm)}</span>
                      <span className="lbl">Margin</span><span /><span className="val">{num(marginMm, setMarginMm)} mm</span>
                    </>}
                    {source === "layers" && <>
                      <span className="lbl">Layers</span><span /><span className="val">{num(nLayers, setNLayers)}</span>
                      <span className="lbl">Feed per layer</span><span /><span className="val">{num(layerThicknessMm, setLayerThicknessMm)} mm</span>
                      <span className="lbl">Margin</span><span /><span className="val">{num(marginMm, setMarginMm)} mm</span>
                    </>}
                    {source === "depth" && <><span className="lbl">Depth</span><span /><span className="val">{num(manualDepthMm, setManualDepthMm)} mm</span></>}
                    <span className="eq" />
                    <span className="lbl strong">Fill depth</span><span className="lbl small">{pct}% of the feed's {FEED_TRAVEL_MM} mm travel</span><span className="tot">{depth.toFixed(1)} mm</span>
                  </div>
                  {source === "job" && !status?.job && <div className="hint">No sliced job is loaded, so this uses the current print settings. Pick a job for an exact amount: <button className="linklike" onClick={onJob}>open the Job tab →</button></div>}
                  {source === "layers" && <div className="hint">Use the FEED advance per layer (larger than the layer thickness), count the precoat layers too, and add the thick precoats' feed to the margin.</div>}
                  <div className="pr-set">
                    <button className="cta primary" disabled={!ok || depth <= 0} onClick={() => setParam({ feed_cavity_mm: depth }, "set feed cavity")}>Set feed cavity to {depth.toFixed(1)} mm</button>
                    <span className="hint">saved now: {fmt(target("feed_cavity_mm"))}</span>
                  </div>
                </>
              )}

              {(cur.id === "build-up" || cur.id === "open-feed") && moves.map(moveRow)}

              {cur.id === "load" && (
                <>
                  {!rc.ok && (
                    <div className="pr-alert" role="alert">
                      <b>Don't pour yet</b>
                      <span>{rc.text}</span>
                    </div>
                  )}
                  {!rc.ok && moveRow(stepMoves("open-feed", lay.s, null, lay)[0])}
                  {action(rc.ok ? 1 : 2, "Pour powder until the cavity is full and level", rc.ok ? "by hand · the recoater is out of the way" : "by hand · after the recoater is at the start",
                    <button className="cta primary" disabled={!rc.ok} onClick={next}>Powder loaded ✓</button>)}
                </>
              )}

              {cur.id === "level" && (
                <>
                  {moves.map(moveRow)}
                  <details className="params pr-fine">
                    <summary>fine adjust · recoater jog &amp; rates</summary>
                    <div className="body">
                      <div className="btnrow">
                        <span className="hint" style={{ marginTop: 0, minWidth: 84 }}>recoater jog</span>
                        <input type="number" inputMode="decimal" value={jogStep} onChange={(e) => setJogStep(e.target.value)} style={{ width: 70 }} />
                        <span className="hint" style={{ marginTop: 0 }}>mm</span>
                        <button className="cta" disabled={!ok || n(jogStep) <= 0} onClick={() => call("jog recoater away", () => api.move(4, "rel", n(jogStep)))}>{gantryJogLabels("right", n(jogStep)).away}</button>
                        <button className="cta" disabled={!ok || n(jogStep) <= 0} onClick={() => call("jog recoater home", () => api.move(4, "rel", -n(jogStep)))}>{gantryJogLabels("right", n(jogStep)).toHome}</button>
                      </div>
                      <div className="btnrow">
                        <span className="hint" style={{ marginTop: 0, minWidth: 84 }}>recoater rate</span>
                        <input type="number" inputMode="decimal" value={rcSpeed} placeholder={am4?.max_speed != null ? String(am4.max_speed) : "mm/s"} disabled={!ok} onChange={(e) => setRcSpeed(e.target.value)} style={{ width: 90 }} />
                        <button className="small" disabled={!ok || rcSpeed === ""} onClick={() => call("set recoater speed", () => api.setAxisMotion(4, { max_speed: Number(rcSpeed) }).then(() => setRcSpeed("")))}>set speed</button>
                        <input type="number" inputMode="decimal" value={rcAccel} placeholder={am4?.max_accel != null ? String(am4.max_accel) : "mm/s²"} disabled={!ok} onChange={(e) => setRcAccel(e.target.value)} style={{ width: 90 }} />
                        <button className="small" disabled={!ok || rcAccel === ""} onClick={() => call("set recoater accel", () => api.setAxisMotion(4, { max_accel: Number(rcAccel) }).then(() => setRcAccel("")))}>set accel</button>
                      </div>
                    </div>
                  </details>
                </>
              )}

              {cur.id === "finish" && (
                <>
                  {action(1, "Capture the primed bed", "saves the feed and build positions for this plan",
                    <button className="cta primary" disabled={!ok} onClick={capture}>Bed is primed — capture</button>)}
                  {action(2, "Go to Print", primed ? "starts from the captured bed" : "enabled once a bed is captured",
                    <button className="cta primary" disabled={!primed} onClick={onPrint}>Go to Print →</button>)}
                </>
              )}

              <div className="pr-nav">
                <button className="small" disabled={step === 0} onClick={() => setStep((x) => Math.max(0, x - 1))}>Back</button>
                <span className="pos">{step + 1} / {WALKTHROUGH_STEPS.length}</span>
                <button className="small" disabled={step === WALKTHROUGH_STEPS.length - 1} onClick={next}>Next</button>
              </div>
            </>
          )}
        </div>

        <div className="pr-side">
          <div className="card">
            <h3>Parameters <span>saved to the operator · used by both modes</span></h3>
            <PrimingFields s={s} edit={edit} setEdit={setEdit} ok={ok} save={save} />
            {invalid && <div className="lock">{p?.validation.join("; ")}</div>}
          </div>
          <div className="card">
            <h3>Primed bed <span>what Print starts from</span></h3>
            {primed ? (
              <div className="kv" style={{ marginTop: 8 }}>
                <span>Feed piston</span><span>{fmt(primed.feed_mm)}</span>
                <span>Build piston</span><span>{fmt(primed.part_mm)}</span>
                <span>Captured</span><span>{new Date(primed.captured_at * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</span>
              </div>
            ) : <div className="hint">No primed bed captured yet. The Print tab starts from the captured bed.</div>}
            {primed && (
              <div className={`pr-note ${primeStatus?.state === "ready" ? "ok" : ""}`}>{primeStatus?.reason || "the operator didn't report which plan"}</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
