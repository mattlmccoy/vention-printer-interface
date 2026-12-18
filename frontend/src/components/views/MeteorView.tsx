import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, type MeteorCalibration, type MeteorCfg, type MeteorCfgHdc, type MeteorOverview, type MeteorSafety, type MeteorTelemetry } from "../../lib/api.ts";
import { cleanMeteorMessage, formatMissing, formatVoltages, headTargets, headVoltageCapNote, headVoltageMax, parseMissing, parseVoltages, voltageLabels } from "../../lib/meteor.ts";
import type { Gates } from "../../lib/format.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { MuteCard } from "../meteor/MuteCard.tsx";
import { OutputsCard } from "../meteor/OutputsCard.tsx";
import { mutedSummary } from "../../lib/mute.ts";
import { LiveTab } from "../meteor/LiveTab.tsx";
import { KeyFigures } from "../meteor/KeyFigures.tsx";
import { useTabActive } from "../meteor/tabActive.ts";
import { EncoderSweepCard } from "../encoder/EncoderSweepCard.tsx";
import { nozzleFigures, operateFigures, setupFigures, type Fig } from "../../lib/meteor_figures.ts";
import type { EncoderLive } from "../../lib/encoder.ts";
import type { NozzleUsage } from "../../lib/nozzle_coverage.ts";
import { NozzleCoveragePanel } from "../meteor/NozzleCoveragePanel.tsx";
import { HealthPanel } from "../meteor/HealthPanel.tsx";
import { NozzleControls } from "../meteor/NozzleControls.tsx";
import { OverclockNote, useWaveformReport } from "../meteor/Overclock.tsx";
import { UnblockerCard } from "../meteor/UnblockerCard.tsx";
import { pairWaveformFiles } from "../../lib/unblocker.ts";
import { WaveformInspectorCard } from "../meteor/WaveformInspectorCard.tsx";
import { ConfirmButton, Field, NumIn, Result, useAction } from "../meteor/ui.tsx";
import { Toggle } from "../Toggle.tsx";
import { CopyCmd } from "../UpdatePanel.tsx";
import { osFromPlatform, type Os } from "../../lib/update.ts";
import type { Call } from "./types.ts";
import { TabActive } from "../meteor/tabActive.ts";
import { METEOR_TABS, meteorTab, type MeteorTab as Tab } from "../../lib/meteor_tabs.ts";
import { QuickActions } from "../QuickActions.tsx";
import { Board } from "../Board.tsx";
import { EditBar, EditPageButton, useEditPage, type EditPageState } from "../EditPage.tsx";

// 4 tabs around what the operator does (was Live / Operate / Health / Nozzles / Setup):
// Printing = live printhead + job queue; Nozzles = clear nozzles, mute, coverage, missing nozzles;
// Heads = head health + head power / tickle; Setup = waveforms, encoder, system, head voltages, outputs.
type Nested = Record<string, Record<string, string>>;
/** The lab PC: runs MetIndustrial (Remote API on 5555/5556) and the MachineMotion link. */
const LAB_PC = "143.215.240.116";
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

/** Meteor control: printhead status, nozzle clearing (spit / clean), head + queue controls, live
 *  voltage trims and nozzle compensation, waveform/cfg setup. All through the operator
 *  (vpi-serve --meteor-host), which interlocks every spit and blocks risky actions mid-print. */
export function MeteorView({ status, gates, call, base = "" }: { status: StatusPayload | null; gates: Gates; call: Call; base?: string }) {
  const [tab, setTab] = useState<Tab>(() => meteorTab(null));
  const ep = useEditPage(`meteor-${tab}`);
  // Tabs already opened stay mounted (hidden) so switching back doesn't reload them or lose their
  // state; their polling pauses while hidden (TabActive).
  const [seen, setSeen] = useState<ReadonlySet<Tab>>(() => new Set<Tab>([tab]));
  const pageRef = useRef<HTMLDivElement>(null);
  const show = (k: Tab) => {
    setTab(k);
    setSeen((s) => (s.has(k) ? s : new Set(s).add(k)));
    pageRef.current?.scrollTo(0, 0);  // the tabs share one scroller: start each tab at the top
  };
  const pane = (k: Tab, node: ReactNode) => seen.has(k) && (
    <TabActive.Provider key={k} value={tab === k}>
      <div className="mtr-pane" hidden={tab !== k}>{node}</div>
    </TabActive.Provider>
  );
  const [tel, setTel] = useState<MeteorTelemetry | null>(null);
  const [ov, setOv] = useState<MeteorOverview | null>(null);
  const [safety, setSafety] = useState<MeteorSafety | null>(null);
  const [cfg, setCfg] = useState<MeteorCfg | null>(null);
  const [cal, setCal] = useState<MeteorCalibration | null>(null);
  const [opOs, setOpOs] = useState<Os | null>(null);
  const busy = gates.printActive;

  const loadTel = () => api.meteorTelemetry().then(setTel).catch(() => setTel(null));
  const loadOv = () => {
    api.meteorOverview().then(setOv).catch(() => setOv(null));
    api.meteorSafety().then(setSafety).catch(() => setSafety(null));
  };
  const loadCfg = () => api.meteorConfig().then(setCfg).catch(() => setCfg(null));
  // Each calibration read makes MetIndustrial log 3 harmless errors, so read it only on demand.
  const loadCal = () => api.meteorCalibration().then(setCal).catch(() => setCal(null));
  useEffect(() => { loadTel(); loadOv(); loadCfg(); }, [gates.reachable]);
  useEffect(() => { api.health().then((h) => setOpOs(osFromPlatform(h.platform ?? null))).catch(() => {}); }, []);
  useEffect(() => { if ((tab === "nozzles" || tab === "setup") && cal == null) loadCal(); }, [tab]);
  useEffect(() => {
    const a = setInterval(loadTel, 1500);
    const b = setInterval(loadOv, 5000);
    return () => { clearInterval(a); clearInterval(b); };
  }, []);

  if (tel && !tel.enabled) {
    // The lab PC runs MetIndustrial itself; any other machine points its operator at the lab PC.
    const onLabPc = opOs === "windows";
    const remote = opOs === "windows" ? null
      : `vpi-serve --meteor-host ${LAB_PC} --meteor-path-map "${opOs === "mac" ? "/Users/$USER" : "$HOME"}/GaTech Dropbox=C:\\Users\\mmccoy49\\GaTech Dropbox"`;
    return (
      <div className="mtr">
        <div className="mtr-head"><h2>Meteor control</h2></div>
        <div className="mtr-card">
          <h3>Not connected to Meteor</h3>
          <p className="sub">
            This operator{opOs ? ` (${opOs === "mac" ? "macOS" : opOs === "windows" ? "Windows" : "Linux"})` : ""} was started without
            the Meteor Remote API. This page stays like this until it is restarted with <code>--meteor-host</code>.
          </p>
          {(onLabPc || opOs === null) && <>
            <p className="sub" style={{ marginTop: 12 }}>On the lab PC (where MetIndustrial runs):</p>
            <CopyCmd command="vpi-serve --backend machinemotion --ip 192.168.0.2 --meteor-host localhost" />
          </>}
          {!onLabPc && <>
            <p className="sub" style={{ marginTop: 12 }}>
              From this computer, point it at the lab PC ({LAB_PC}). Stop the background operator first, and be on
              campus or the GT VPN; check with <code>nc -zv -G 3 {LAB_PC} 5555</code>.
            </p>
            <CopyCmd command={remote ?? `vpi-serve --meteor-host ${LAB_PC}`} />
          </>}
          <p className="sub" style={{ marginTop: 12 }}>MetIndustrial/MetPrint needs Setup → System Configuration → Meteor Remote API → “Accept TCP Commands” (ports 5555/5556).</p>
        </div>
      </div>
    );
  }

  const targets = headTargets(cfg?.head_drivers ?? []);
  return (
    <div className="mtr" ref={pageRef}>
      <QuickActions gates={gates} call={call} status={status} editing={ep.editing} hidden={ep.hidden} onToggle={ep.toggleHidden} />
      <div className="mtr-head">
        <h2>Meteor control</h2>
        {busy && <span className="chip warn">print in progress</span>}
        <nav className="mtr-tabs">{METEOR_TABS.map(([k, label]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => { ep.done(); show(k); }}>{label}</button>)}</nav>
        <EditPageButton ep={ep} />
      </div>
      <EditBar ep={ep} />
      <StatusStrip tel={tel} ov={ov} busy={busy} onRefresh={() => { loadTel(); loadOv(); loadCfg(); }} />
      {mutedSummary(safety) && <div className="lock" role="status" style={{ color: "var(--warn)", marginTop: 0 }}>{mutedSummary(safety)} Unmute in Nozzles › Mute.</div>}

      {pane("printing", (
        <LiveTab status={status} ep={ep}>
          <QueueCard ov={ov} busy={busy} onChanged={loadOv} confirms={tel?.confirms ?? []} />
        </LiveTab>
      ))}

      {pane("nozzles", (
        <NozzlesTab base={base} cal={cal} cfg={cfg} busy={busy} onSaved={setCal}
          figs={operateFigures({ tel, ov, safety })} onMuted={loadOv} ep={ep}
          clear={(
            <div className="mtr-card">
              <h3>Clear nozzles</h3>
              <p className="sub">Fires only with the printhead stopped over the spittoon — never onto the bed.</p>
              <NozzleControls status={status} tel={tel} targets={targets} onChanged={loadTel} />
              <UnblockerCard bare cal={cal} cfg={cfg} busy={busy} />
              <div className="mtr-sect">
                <div className="t">Recent</div>
                {(tel?.spits?.length ?? 0) === 0 ? <div className="mtr-empty">Nothing fired yet this session.</div> : (
                  <div className="mtr-log">
                    {tel!.spits!.slice(-6).reverse().flatMap((s, i) => [
                      <span key={`t${i}`}>{clock(s.t)}</span>, <b key={`c${i}`}>×{s.count.toLocaleString()}</b>,
                      <span key={`r${i}`}>{s.reason}{s.layer != null ? ` · layer ${s.layer}` : ""}</span>,
                    ])}
                  </div>
                )}
              </div>
            </div>
          )} />
      ))}

      {pane("heads", (
        <HealthPanel ep={ep}>
          <PrintheadCard busy={busy} baseHz={tel?.base_freq_hz ?? cfg?.tickle_freq_hz ?? null} onChanged={loadTel} />
        </HealthPanel>
      ))}

      {pane("setup", (<>
        <SetupFigures cfg={cfg} tel={tel} />
        <Board key={ep.epoch} page="meteor-setup" editing={ep.editing}
          defaults={[["inspector", "waveforms", "encoder", "system"], ["voltages", "outputs"]]}
          items={{
            inspector: <WaveformInspectorCard baseHz={tel?.base_freq_hz ?? null} />,
            waveforms: <WaveformCard cfg={cfg} busy={busy} onSaved={setCfg} canRestart={Boolean(tel?.local && tel?.app)} />,
            encoder: <EncoderSweepCard />,
            system: <SystemCard cfg={cfg} cal={cal} />,
            voltages: <VoltageCard cal={cal} cfg={cfg} busy={busy} onSaved={setCal} />,
            outputs: <OutputsCard busy={busy} />,
          }} />
      </>))}
    </div>
  );
}

/** Nozzles: clear them and the job's coverage (main) beside mute and Meteor's missing-nozzle list
 *  (side). Two figure rows: spittoon / last spit / queue / mutes, then missing / voltage / coverage. */
function NozzlesTab({ base, cal, cfg, busy, onSaved, figs, onMuted, clear, ep }: {
  base: string; cal: MeteorCalibration | null; cfg: MeteorCfg | null; busy: boolean; onSaved: (c: MeteorCalibration) => void;
  figs: Fig[]; onMuted: () => void; clear: ReactNode; ep: EditPageState;
}) {
  const [usage, setUsage] = useState<NozzleUsage | null>(null);
  return (<>
    <KeyFigures figs={[...figs, ...nozzleFigures({ cal, headType: cfg?.head_type ?? null, usage })]} />
    <Board key={ep.epoch} page="meteor-nozzles" editing={ep.editing}
      defaults={[["clear", "coverage"], ["mute", "missing"]]}  /* ~1,520 │ 1,300 px with Mute folded */
      items={{
        clear,
        missing: <MissingNozzlesCard cal={cal} busy={busy} onSaved={onSaved} />,
        mute: <MuteCard busy={busy} onChanged={onMuted} />,
        coverage: <div className="board-stack"><NozzleCoveragePanel base={base} onUsage={setUsage} /></div>,
      }} />
  </>);
}

/** Setup's figures need the encoder calibration; read it every 5 s while the tab is shown. */
function SetupFigures({ cfg, tel }: { cfg: MeteorCfg | null; tel: MeteorTelemetry | null }) {
  const [enc, setEnc] = useState<EncoderLive | null>(null);
  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    let live = true;
    const load = () => api.meteorEncoder().then((r) => { if (live) setEnc(r); }).catch(() => { if (live) setEnc(null); });
    load();
    const t = setInterval(load, 5000);
    return () => { live = false; clearInterval(t); };
  }, [active]);
  return <KeyFigures figs={setupFigures({ cfg, tel, encoder: enc })} />;
}

function StatusStrip({ tel, ov, busy, onRefresh }: { tel: MeteorTelemetry | null; ov: MeteorOverview | null; busy: boolean; onRefresh: () => void }) {
  const [showRoutine, setShowRoutine] = useState(false);
  const [res, run] = useAction();
  const enc = typeof tel?.encoder === "object" ? tel.encoder : null;
  const temp = typeof tel?.head_temp_c === "number" ? tel.head_temp_c : null;
  const queue = Array.isArray(ov?.queue) ? ov.queue : [];
  const job = ov?.current_job?.jobId ? ov.current_job : null;
  const mode = typeof ov?.print_mode === "string" ? ov.print_mode : "—";
  const errs = tel?.errors ?? [];
  const real = errs.filter((e) => !e.benign);
  const routine = errs.filter((e) => e.benign);
  const shown = showRoutine ? errs : real;
  return (
    <>
      <div className="mtr-strip">
        <div className="mtr-stat">
          <span className="k">Meteor</span>
          <span className="v"><i className={`mtr-dot ${tel?.reachable ? "ok" : ""}`} />{tel?.reachable ? (tel.app?.name.replace(".exe", "") ?? "connected") : "offline"}
            {tel?.local === false && tel.host && <small>on {tel.host}</small>}
            {tel?.reachable && <small>{tel.downlink ? "events on" : "events off"}</small>}</span>
        </div>
        <div className="mtr-stat"><span className="k">Head temp</span><span className="v">{temp != null ? `${temp.toFixed(1)} °C` : "—"}{temp === 0 && <small>heads off?</small>}</span></div>
        <div className="mtr-stat"><span className="k">Encoder</span><span className="v">{enc?.scanningabsxcount ?? "—"}<small>px · {enc?.frequency ?? 0} Hz</small></span></div>
        <div className="mtr-stat"><span className="k">Print mode</span><span className="v">{mode}</span></div>
        <div className="mtr-stat"><span className="k">Job</span><span className="v">{job ? job.jobId : queue.length ? `${queue.length} queued` : "none"}{job && <small>{job.jobState} · {job.printedNum ?? 0} printed</small>}</span></div>
        <div className="mtr-actions">
          <button className="mtr-btn ghost" onClick={onRefresh}>Refresh</button>
          {tel?.local && tel.app && (
            <ConfirmButton label="Restart" confirm={`Restart ${tel.app.name.replace(".exe", "")}?`} yes="Restart" disabled={busy}
              title={busy ? "Not while a print is in progress" : "Shut down and relaunch MetIndustrial (loads cfg changes)"}
              onConfirm={() => run("Restart", () => api.meteorRestart(), () => "Restarting — reconnects in about 20 s.")} />
          )}
          {tel?.local && !tel.app && (
            <button className="mtr-btn" onClick={() => run("Launch", () => api.meteorRestart("MetIndustrial.exe"), () => "Launching MetIndustrial…")}>Launch MetIndustrial</button>
          )}
        </div>
      </div>
      <Result state={res} />
      {shown.length > 0 && (
        <div className="mtr-alert">
          <b>PrintEngine</b>
          <span>{shown.slice(-3).reverse().map((e) => `${clock(e.t)} ${cleanMeteorMessage(e.text)}`).join(" · ")}</span>
        </div>
      )}
      {routine.length > 0 && (
        <div className="mtr-note">
          {routine.length} routine Meteor message{routine.length === 1 ? "" : "s"} {showRoutine ? "shown" : "hidden"} (calibration reads log “Invalid row in GetVDefault”; harmless).{" "}
          <button onClick={() => setShowRoutine(!showRoutine)}>{showRoutine ? "hide" : "show"}</button>
        </div>
      )}
    </>
  );
}

function PrintheadCard({ busy, baseHz, onChanged }: { busy: boolean; baseHz: number | null; onChanged: () => void }) {
  const [hz, setHz] = useState<number | null>(baseHz);
  const [res, run] = useAction();
  const [wf] = useWaveformReport();
  const maxHz = wf?.print_max_hz ?? null;
  const [ocOk, setOcOk] = useState(false);
  useEffect(() => { if (baseHz != null) setHz(baseHz); }, [baseHz]);
  const duringPrint = busy ? "Print in progress — " : "";
  return (
    <div className="mtr-card">
      <h3>Printhead</h3>
      <div className="mtr-row">
        <div className="l"><b>Head power</b><span>{busy ? "Locked while a print is in progress" : "All heads on PCC 1"}</span></div>
        <ConfirmButton label="On" confirm="Power heads on?" yes="On" disabled={busy} onConfirm={() => run("Heads on", () => api.meteorHeadPower(true), () => "Heads powering on.")} />
        <ConfirmButton label="Off" confirm="Power off? Ink can dry in the nozzles." yes="Off" tone="danger" disabled={busy} onConfirm={() => run("Heads off", () => api.meteorHeadPower(false), () => "Heads powered off.")} />
      </div>
      <div className="mtr-row">
        <div className="l"><b>Idle tickle</b><span>Sub-jetting pulses while the head is still</span></div>
        <ConfirmButton label="On" confirm={busy ? `${duringPrint}tickle on?` : null} yes="On" onConfirm={() => run("Tickle on", () => api.meteorTickle(true, busy), () => "Idle tickle on.")} />
        <ConfirmButton label="Off" confirm={busy ? `${duringPrint}tickle off?` : null} yes="Off" onConfirm={() => run("Tickle off", () => api.meteorTickle(false, busy), () => "Idle tickle off.")} />
      </div>
      <div className="mtr-row">
        <div className="l"><b>Spit / tickle frequency</b><span>Default for spits, cleans and idle tickle · until Meteor restarts</span></div>
        <NumIn value={hz} onChange={(v) => { setHz(v); setOcOk(false); }} min={82} max={100000} width={96} className="mtr-num" />
        <ConfirmButton label="Set" confirm={busy ? `${duringPrint}change frequency?` : null} yes="Set"
          disabled={hz == null || hz < 82 || hz > 100000 || (maxHz != null && hz > maxHz && !ocOk)}
          onConfirm={() => run("Set frequency", () => api.meteorTickleFrequency(hz!, busy, ocOk).then(onChanged), () => `Frequency set to ${hz!.toLocaleString()} Hz.`)} />
      </div>
      {baseHz != null && hz === baseHz && <OverclockNote freqHz={baseHz} maxHz={maxHz}
        onUseLimit={(h) => { setHz(h); setOcOk(false); }} />}
      {hz != null && hz !== baseHz && <OverclockNote freqHz={hz} maxHz={maxHz} confirmed={ocOk} onConfirm={setOcOk}
        onUseLimit={(h) => { setHz(h); setOcOk(false); }} />}
      <Result state={res} />
    </div>
  );
}

function QueueCard({ ov, busy, onChanged, confirms }: {
  ov: MeteorOverview | null; busy: boolean; onChanged: () => void; confirms: Array<{ layer: number; state: string; waited_s: number }>;
}) {
  const [res, run] = useAction();
  const queue = Array.isArray(ov?.queue) ? ov.queue : [];
  const job = ov?.current_job?.jobId ? ov.current_job : null;
  const op = (operate: string, label: string, jobid = "") => run(label, () => api.meteorQueue(operate, jobid, busy).then(onChanged), () => `${label} — done.`);
  return (
    <div className="mtr-card">
      <h3>Meteor job queue</h3>
      <p className="sub">{job ? `${job.jobId} · ${job.jobState} · ${job.printedNum ?? 0} printed` : queue.length ? `${queue.length} job set(s) queued` : "Empty — the print routine queues its own job when Meteor control is on."}</p>
      <div className="mtr-btns" style={{ marginTop: 0 }}>
        <button className="mtr-btn" disabled={busy} title={busy ? "The print routine drives the queue during a print" : undefined} onClick={() => op("start", "Start queue")}>Start</button>
        <ConfirmButton label="Pause" confirm={busy ? "Pause Meteor mid-print?" : null} yes="Pause" onConfirm={() => op("pause", "Pause")} />
        <ConfirmButton label="Resume" confirm={busy ? "Resume Meteor mid-print?" : null} yes="Resume" onConfirm={() => op("unpause", "Resume")} />
        <ConfirmButton label="Stop" confirm={busy ? "Stop Meteor? The print faults at its next page check." : null} yes="Stop" tone="danger" onConfirm={() => op("stop", "Stop")} />
      </div>
      {queue.length > 0 && (
        <div className="mtr-chips" style={{ marginTop: 12 }}>
          {queue.map((id) => (
            <span key={id} className="mtr-chip">{id}
              {!busy && <ConfirmButton label="×" confirm={`Delete ${id}?`} yes="Delete" tone="danger" onConfirm={() => op("delete", `Delete ${id}`, id)} />}
            </span>
          ))}
        </div>
      )}
      <div className="mtr-sect">
        <div className="t">Test trigger <span>one software product detect — the next queued page prints on the next pass</span></div>
        <ConfirmButton label="Fire test trigger" confirm="Fire a product detect now?" yes="Fire" tone="danger" disabled={busy}
          onConfirm={() => run("Test trigger", api.meteorForcePd, () => "Product detect sent.")} />
      </div>
      {confirms.length > 0 && (
        <div className="mtr-sect">
          <div className="t">Page confirmations</div>
          <div className="mtr-log">
            {confirms.slice(-6).reverse().flatMap((c, i) => [
              <span key={`l${i}`}>layer {c.layer}</span>, <b key={`s${i}`}>{c.state}</b>, <span key={`w${i}`}>{c.waited_s.toFixed(2)} s</span>,
            ])}
          </div>
        </div>
      )}
      <Result state={res} />
    </div>
  );
}

function VoltageCard({ cal, cfg, busy, onSaved }: { cal: MeteorCalibration | null; cfg: MeteorCfg | null; busy: boolean; onSaved: (c: MeteorCalibration) => void }) {
  const hv = (cal?.HeadVoltages ?? {}) as Nested;
  const [draft, setDraft] = useState<Nested>({});
  const [res, run] = useAction();
  useEffect(() => { setDraft(JSON.parse(JSON.stringify(hv)) as Nested); }, [JSON.stringify(hv)]);
  const headType = cfg?.head_type ?? "";
  // Xaar 2002 reports Vhead + 4 row trims + 3 spare entries: show 5, preserve the spares.
  const shownN = headType === "Xaar200X" ? 5 : 8;
  const heads = Object.entries(draft).flatMap(([plane, hs]) => Object.keys(hs).map((head) => ({ plane, head })));
  const n = Math.min(shownN, Math.max(0, ...heads.map(({ plane, head }) => parseVoltages(draft[plane][head]).length)));
  const labels = voltageLabels(headType, n);
  const dirty = JSON.stringify(draft) !== JSON.stringify(hv);
  const set = (plane: string, head: string, i: number, v: number | null) => {
    const arr = parseVoltages(draft[plane]?.[head] ?? "");
    while (arr.length <= i) arr.push(null);
    arr[i] = v;
    setDraft({ ...draft, [plane]: { ...draft[plane], [head]: formatVoltages(arr) } });
  };
  return (
    <div className="mtr-card">
      <h3>Head voltages</h3>
      <p className="sub">Live — Meteor applies and saves these to its config.{cfg?.force_immediate_voltage_update === "1" ? " Takes effect mid-print." : " Mid-print changes need “live voltage updates” (Setup)."}</p>
      {cal == null ? <div className="mtr-empty">Loading from Meteor…</div> : heads.length === 0 ? <div className="mtr-empty">Meteor reported no voltages.</div> : (
        <div style={{ display: "grid", gap: 14 }}>
          {heads.map(({ plane, head }) => {
            const vals = parseVoltages(draft[plane][head]);
            const orig = parseVoltages(hv[plane]?.[head] ?? "");
            return (
              <div key={`${plane}:${head}`}>
                {heads.length > 1 && <div className="mtr-note" style={{ marginBottom: 8 }}>Plane {plane} · head {head}</div>}
                <div className="mtr-fields">
                  {labels.map((l, i) => (
                    <Field key={i} label={l.replace(" (V)", " (V)")}>
                      <NumIn value={vals[i] ?? null} onChange={(v) => set(plane, head, i, v)} step={i === 0 ? 0.1 : 0.0625} width={92}
                        className={vals[i] !== orig[i] ? "dirty" : ""} />
                    </Field>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
      <div className="mtr-btns">
        <ConfirmButton tone="primary" label="Apply" disabled={!dirty} yes="Apply"
          confirm={busy ? "Print in progress — change voltages now?" : "Apply these voltages to the heads?"}
          onConfirm={() => run("Apply voltages", () => api.meteorSetCalibration({ HeadVoltages: draft }, busy).then((r) => onSaved(r.calibration)), () => "Voltages applied.")} />
        <button className="mtr-btn ghost" disabled={!dirty} onClick={() => setDraft(JSON.parse(JSON.stringify(hv)) as Nested)}>Reset</button>
      </div>
      <Result state={res} />
      <div className="mtr-note" style={{ marginTop: 10 }}>Meteor refuses changes while its own Setup window is open.</div>
    </div>
  );
}

function MissingNozzlesCard({ cal, busy, onSaved }: { cal: MeteorCalibration | null; busy: boolean; onSaved: (c: MeteorCalibration) => void }) {
  const mn = (cal?.MissingNozzles ?? {}) as Record<string, string>;
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [add, setAdd] = useState<Record<string, string>>({});
  const [res, run] = useAction();
  useEffect(() => { setDraft({ ...mn }); }, [JSON.stringify(mn)]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(mn);
  return (
    <div className="mtr-card">
      <h3>Missing nozzles</h3>
      <p className="sub">Meteor stops firing these and compensates with their neighbours.</p>
      {cal == null ? <div className="mtr-empty">Loading from Meteor…</div> : Object.entries(draft).map(([plane, str]) => {
        const list = parseMissing(str);
        return (
          <div key={plane} style={{ marginBottom: 14 }}>
            <div className="mtr-note" style={{ marginBottom: 8 }}>Plane {plane}</div>
            <div className="mtr-chips">
              {list.length === 0 && <span className="mtr-empty">None</span>}
              {list.map((m) => (
                <span key={`${m.head}:${m.nozzle}`} className="mtr-chip">head {m.head} · #{m.nozzle}
                  <button title="remove" onClick={() => setDraft({ ...draft, [plane]: formatMissing(list.filter((x) => x !== m)) })}>×</button></span>
              ))}
            </div>
            <div className="mtr-fields" style={{ marginTop: 10 }}>
              <Field label="Add (head:nozzle, …)"><input type="text" style={{ width: 200 }} placeholder="1:512, 1:1033" value={add[plane] ?? ""} onChange={(e) => setAdd({ ...add, [plane]: e.target.value })} /></Field>
              <button className="mtr-btn" disabled={!parseMissing(add[plane] ?? "").length}
                onClick={() => { setDraft({ ...draft, [plane]: formatMissing([...list, ...parseMissing(add[plane] ?? "")]) }); setAdd({ ...add, [plane]: "" }); }}>Add</button>
            </div>
          </div>
        );
      })}
      <div className="mtr-btns">
        <ConfirmButton tone="primary" label="Apply" disabled={!dirty} yes="Apply"
          confirm={busy ? "Print in progress — change compensation now?" : "Apply nozzle compensation?"}
          onConfirm={() => run("Apply nozzles", () => api.meteorSetCalibration({ MissingNozzles: draft }, busy).then((r) => onSaved(r.calibration)), () => "Nozzle compensation applied.")} />
        <button className="mtr-btn ghost" disabled={!dirty} onClick={() => setDraft({ ...mn })}>Reset</button>
      </div>
      <Result state={res} />
    </div>
  );
}

function WaveformCard({ cfg, busy, onSaved, canRestart }: { cfg: MeteorCfg | null; busy: boolean; onSaved: (c: MeteorCfg) => void; canRestart: boolean }) {
  const [rows, setRows] = useState<Record<string, { waveform_idx: number; head_voltage: number | null }>>({});
  const [slot, setSlot] = useState<number | null>(30);
  const [slotFile, setSlotFile] = useState("");
  const [files, setFiles] = useState<string[]>([]);
  const [saved, setSaved] = useState<string | null>(null);
  const [res, run] = useAction();
  useEffect(() => { api.meteorWaveformFiles().then((r) => setFiles(r.files)).catch(() => setFiles([])); }, []);
  // Lab 2026-12-17: "Choose…" only listed Meteor's own folders, so it had nothing new to add. It now
  // offers the shared waveform library first and "From this computer…"; both install into the slot.
  const [libFiles, setLibFiles] = useState<string[]>([]);
  useEffect(() => { api.meteorWaveformLibrary().then((r) => setLibFiles(r.files)).catch(() => setLibFiles([])); }, []);
  const pickRef = useRef<HTMLInputElement>(null);
  const installed = (r: unknown) => {
    const x = r as { slot: number; restart_required: boolean };
    setSaved("");
    void api.meteorConfig().then(onSaved).catch(() => undefined);
    return x.restart_required ? `Slot #${x.slot} added. Restart MetPrint once to load it (or UNBLOCK does it).` : `Already in slot #${x.slot}.`;
  };
  const fromComputer = (list: FileList | null) => {
    if (!list?.length) return;
    const fs = Array.from(list);
    const pair = pairWaveformFiles(fs.map((f) => f.name));
    if (pair.error) { void run("Add slot", () => Promise.reject(new Error(pair.error!))); return; }
    void run("Add slot", async () => api.meteorInstallWaveform({
      name: fs[pair.txt!].name, txt: await fs[pair.txt!].text(), plt: pair.plt != null ? await fs[pair.plt].text() : null, slot: slot ?? undefined,
    }), installed);
    if (pickRef.current) pickRef.current.value = "";
  };
  useEffect(() => {
    if (!cfg) return;
    setRows(Object.fromEntries(cfg.head_drivers.filter((d) => d.used).map((d) => [`${d.pcc}:${d.hdc}`, { waveform_idx: d.waveform_idx, head_voltage: d.head_voltage }])));
  }, [cfg?.modified]);
  if (!cfg) return <div className="mtr-card"><h3>Waveforms</h3><div className="mtr-empty">Meteor config file not found.</div></div>;
  const [lo, hi] = cfg.voltage_range;
  const used = cfg.head_drivers.filter((d) => d.used);
  const changes = used.flatMap((d) => {
    const r = rows[`${d.pcc}:${d.hdc}`];
    if (!r) return [];
    const out: { pcc: number; hdc: number; waveform_idx?: number; head_voltage?: number } = { pcc: d.pcc, hdc: d.hdc };
    if (r.waveform_idx !== d.waveform_idx) out.waveform_idx = r.waveform_idx;
    if (r.head_voltage != null && r.head_voltage !== d.head_voltage) out.head_voltage = r.head_voltage;
    return Object.keys(out).length > 2 ? [out] : [];
  });
  // Per HDC the ceiling is the head type's range, or lower where a row's offset + ASIC trim
  // would take an ASIC past the printhead's drive limit (29 V for the Aquinox).
  const vMax = (d: MeteorCfgHdc) => headVoltageMax(hi, d.drive);
  const badV = used.some((d) => { const r = rows[`${d.pcc}:${d.hdc}`]; return r?.head_voltage != null && (r.head_voltage < lo || r.head_voltage > vMax(d)); });
  const save = (label: string, body: Parameters<typeof api.meteorSetConfig>[0]) =>
    run(label, () => api.meteorSetConfig(body).then((r) => { onSaved(r); setSaved(r.backup ?? ""); }), () => `${label} — saved to ${cfg.path.split(/[\\/]/).pop()}.`);
  const wfName = (i: number) => cfg.waveforms.find((w) => w.idx === i)?.name ?? `#${i}`;
  return (
    <div className="mtr-card">
      <h3>Waveforms</h3>
      <p className="sub">Saved to the Meteor config (backed up first) and loaded when MetIndustrial restarts.{busy ? " Locked while a print is in progress." : ""}</p>
      <div style={{ display: "grid", gap: 14 }}>
        {used.map((d) => {
          const k = `${d.pcc}:${d.hdc}`;
          const r = rows[k] ?? { waveform_idx: d.waveform_idx, head_voltage: d.head_voltage };
          return (
            <div key={k}>
              {used.length > 1 && <div className="mtr-note" style={{ marginBottom: 8 }}>HDC {k}</div>}
              <div className="mtr-fields">
                <Field label={used.length > 1 ? "Waveform" : `Waveform · HDC ${k}`}>
                  <select disabled={busy} className={r.waveform_idx !== d.waveform_idx ? "dirty" : ""} value={r.waveform_idx} style={{ maxWidth: "100%" }}
                    onChange={(e) => setRows({ ...rows, [k]: { ...r, waveform_idx: Number(e.target.value) } })}>
                    {cfg.waveforms.map((w) => <option key={w.idx} value={w.idx}>#{w.idx} · {w.name.replace(/\.txt$/, "")}</option>)}
                  </select>
                </Field>
                <Field label={`Drive voltage (${lo}–${vMax(d)} V)`}>
                  <NumIn value={r.head_voltage} min={lo} max={vMax(d)} step={0.1} width={92} className={r.head_voltage !== d.head_voltage ? "dirty" : ""}
                    onChange={(v) => setRows({ ...rows, [k]: { ...r, head_voltage: v } })} />
                </Field>
              </div>
              {headVoltageCapNote(hi, d.drive) && <div className="mtr-note" style={{ marginTop: 6 }} data-testid="drive-cap-note">{headVoltageCapNote(hi, d.drive)}.</div>}
              {d.drive?.over && <div className="mtr-why" style={{ marginTop: 6 }} data-testid="drive-over">Saved now at {d.head_voltage} V, row {d.drive.row} reaches {d.drive.max_vdd2?.toFixed(2)} V, over the {d.drive.limit_v} V limit. Lower it and save.</div>}
            </div>
          );
        })}
      </div>
      {badV && <div className="mtr-why" style={{ marginTop: 10 }}>Drive voltage must be {lo} V or more and at most the maximum shown for each HDC ({cfg.head_type}).</div>}
      <div className="mtr-btns">
        <ConfirmButton tone="primary" label="Save" yes="Save" disabled={busy || badV || changes.length === 0}
          confirm={`Write ${changes.map((c) => `HDC ${c.pcc}:${c.hdc}${c.waveform_idx ? ` → ${wfName(c.waveform_idx)}` : ""}${c.head_voltage != null ? ` ${c.head_voltage} V` : ""}`).join(", ")}?`}
          onConfirm={() => save("Head drivers", { head_drivers: changes })} />
        <button className="mtr-btn ghost" disabled={changes.length === 0} onClick={() => setRows(Object.fromEntries(used.map((d) => [`${d.pcc}:${d.hdc}`, { waveform_idx: d.waveform_idx, head_voltage: d.head_voltage }])))}>Reset</button>
      </div>

      <div className="mtr-sect">
        <div className="t">Waveform slots <span>the files the config can select</span></div>
        <table className="mtr-table">
          <tbody>
            {cfg.waveforms.map((w) => (
              <tr key={w.idx}><td className="num" style={{ width: 48 }}>#{w.idx}</td><td title={w.path}>{w.name}</td>
                <td style={{ textAlign: "right" }}>{w.exists ? <span className="mtr-note">ok</span> : <span className="mtr-why">file missing</span>}</td></tr>
            ))}
          </tbody>
        </table>
        <div className="mtr-fields" style={{ marginTop: 12 }}>
          <Field label="Slot"><NumIn value={slot} onChange={setSlot} min={1} max={40} width={70} /></Field>
          <Field label="Waveform file">
            <select value={slotFile} onChange={(e) => setSlotFile(e.target.value)} style={{ maxWidth: 320 }}>
              <option value="">Choose…</option>
              {libFiles.length > 0 && <optgroup label="Shared waveform library">
                {libFiles.map((f) => <option key={`lib:${f}`} value={`lib:${f}`}>{f}</option>)}
              </optgroup>}
              <option value="pc:">From this computer…</option>
              {files.length > 0 && <optgroup label="Already on the Meteor PC">
                {files.map((f) => <option key={f} value={f}>{f.split(/[\\/]/).slice(-2).join(" / ")}</option>)}
              </optgroup>}
            </select>
            <input ref={pickRef} type="file" multiple accept=".txt,.plt" hidden onChange={(e) => fromComputer(e.target.files)} />
          </Field>
          <ConfirmButton label="Add slot" yes="Save" disabled={busy || !slotFile || slot == null || slot < 1 || slot > 40}
            confirm={slotFile === "pc:" ? null : `Save slot #${slot} = ${slotFile.replace(/^lib:/, "").split(/[\\/]/).pop()}?`}
            onConfirm={() => slotFile === "pc:" ? pickRef.current?.click()
              : slotFile.startsWith("lib:") ? void run(`Slot #${slot}`, () => api.meteorInstallWaveform({ library_name: slotFile.slice(4), slot: slot ?? undefined }), installed)
                : save(`Slot #${slot}`, { waveform_slots: { [String(slot)]: slotFile } })} />
        </div>
      </div>
      <Result state={res} />
      {saved != null && (
        <div className="mtr-banner">
          Saved — restart MetIndustrial to load it.{saved ? ` Backup: ${saved.split(/[\\/]/).pop()}` : ""}
          {canRestart && <ConfirmButton label="Restart now" confirm="Restart MetIndustrial?" yes="Restart" tone="danger" disabled={busy}
            onConfirm={() => run("Restart", () => api.meteorRestart().then(() => setSaved(null)), () => "Restarting — reconnects in about 20 s.")} />}
        </div>
      )}
    </div>
  );
}

function SystemCard({ cfg, cal }: { cfg: MeteorCfg | null; cal: MeteorCalibration | null }) {
  const [fiv, setFiv] = useState(false);
  const [res, run] = useAction();
  useEffect(() => { setFiv(cfg?.force_immediate_voltage_update === "1"); }, [cfg?.modified]);
  if (!cfg) return null;
  const snapshot: Array<[string, string]> = [];
  const flat = (name: string, v: unknown) => {
    if (typeof v === "string") snapshot.push([name, v || "—"]);
    else if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) flat(`${name} ${k}`, x);
  };
  for (const k of ["ImagePositions", "PlanePositions", "HeadPositions", "StitchBalance", "StitchAdjust", "ColourBalances"]) flat(k, cal?.[k]);
  const fivChanged = fiv !== (cfg.force_immediate_voltage_update === "1");
  return (
    <div className="mtr-card">
      <h3>System</h3>
      <table className="mtr-table">
        <tbody>
          <tr><td>Config file</td><td className="num" title={cfg.path}>{cfg.path.split(/[\\/]/).pop()}</td></tr>
          <tr><td>Head</td><td className="num">{cfg.head_type} · {cfg.pcc_type}</td></tr>
          <tr><td>Resolution</td><td className="num">{cfg.xdpi} dpi · {cfg.bits_per_pixel} bpp</td></tr>
          <tr><td>Scanning</td><td className="num">{cfg.scanning === "1" ? "yes" : "no"}</td></tr>
          <tr><td>Spit / tickle frequency</td><td className="num">{cfg.tickle_freq_hz?.toLocaleString() ?? "—"} Hz</td></tr>
          <tr><td>Meteor auto-spit</td><td className="num">{cfg.auto_spit.active === "1" ? `every ${cfg.auto_spit.seconds} s ×${cfg.auto_spit.count}` : "off — the operator spits"}</td></tr>
        </tbody>
      </table>
      <div className="mtr-sect">
        <div className="mtr-row" style={{ paddingTop: 0 }}>
          <div className="l"><b>Live voltage updates</b><span>Let voltage changes take effect mid-print (ForceImmediateVoltageUpdate)</span></div>
          <Toggle checked={fiv} onChange={setFiv} />
          <ConfirmButton label="Save" yes="Save" disabled={!fivChanged} confirm={`${fiv ? "Enable" : "Disable"} live voltage updates?`}
            onConfirm={() => run("Live voltage updates", () => api.meteorSetConfig({ force_immediate_voltage_update: fiv }), () => "Saved — applies after a MetIndustrial restart.")} />
        </div>
      </div>
      <Result state={res} />
      <details className="mtr-sect">
        <summary>Calibration snapshot (read-only)</summary>
        {cal == null ? <div className="mtr-empty" style={{ marginTop: 8 }}>Loading…</div> : (
          <table className="mtr-table" style={{ marginTop: 8 }}>
            <tbody>{snapshot.map(([k, v]) => <tr key={k}><td>{k}</td><td className="num">{v}</td></tr>)}</tbody>
          </table>
        )}
      </details>
    </div>
  );
}
