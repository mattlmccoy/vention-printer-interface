import { useState } from "react";
import { api, type MeteorSpitResult, type MeteorTelemetry } from "../../lib/api.ts";
import { cleanFires, spitDurationS, spitMode, type HeadTarget } from "../../lib/meteor.ts";
import type { StatusPayload } from "../../lib/telemetry.ts";
import { ConfirmButton, Field, NumIn, Result, useAction } from "./ui.tsx";
import { AutoSpitRow } from "./AutoSpitRow.tsx";
import { OverclockNote, useWaveformReport } from "./Overclock.tsx";
import { loadQuickDefaults, saveQuickDefaults } from "../../lib/quick_actions.ts";

const quickStore = typeof localStorage === "undefined" ? null : localStorage;

const fmtInt = (n: number) => n.toLocaleString();

/** Spit + timed clean. Every request is position-interlocked by the operator (printhead stopped
 *  over the spittoon); this panel shows that interlock as a checklist so a disabled button always
 *  says why. `compact` = the Print tab version (spit only). */
export function NozzleControls({ status, tel, targets, compact = false, onChanged }: {
  status: StatusPayload | null; tel: MeteorTelemetry | null; targets: HeadTarget[];
  compact?: boolean; onChanged?: () => void;
}) {
  const [targetIdx, setTargetIdx] = useState(0);
  const remembered = loadQuickDefaults(quickStore); // shared with the Jet & clean window
  const [count, setCount] = useState<number | null>(remembered.spitCount);
  const [spitHz, setSpitHz] = useState<number | null>(null);
  const [park, setPark] = useState(true);
  const [byEye, setByEye] = useState(false);
  const [cleanS, setCleanS] = useState<number | null>(remembered.cleanS);
  const [cleanHz, setCleanHz] = useState<number | null>(null);
  const [res, run] = useAction();

  const target = targets[targetIdx] ?? targets[0] ?? { pcc: 0, hdc: 0, label: "All heads" };
  const printState = status?.print?.state ?? null;
  const meteorControl = Boolean(status?.print?.plan?.meteor_control);
  const mode = spitMode(printState, meteorControl);
  const baseHz = tel?.base_freq_hz ?? 9000;
  const clean = tel?.clean ?? null;
  const cleaning = clean?.state === "running";

  const connected = tel?.reachable === true;
  const controller = status?.controller?.state === "connected";
  const armed = status?.controller?.armed === true;
  const posKnown = tel?.printhead_mm != null;
  // No controller => no position: the operator may confirm by eye (idle only; a real position
  // always overrides this in the backend).
  const canAttest = mode === "idle" && !controller;
  const attested = canAttest && byEye;
  const atSpit = tel?.at_spittoon === true || attested;
  const parking = mode === "idle" && park && !canAttest;

  const checks: Array<[string, boolean]> = canAttest ? [
    ["Meteor connected", connected],
    ["controller connected", false],
    ["position checked by eye", attested],
  ] : [
    ["Meteor connected", connected],
    [controller ? "position known" : "controller connected", controller && posKnown],
    ...(parking ? [["armed (to park)", armed] as [string, boolean]] : [[`over spittoon · ${tel?.spittoon_mm?.toFixed(0) ?? "—"} mm`, atSpit] as [string, boolean]]),
  ];
  const blockedWhy = !connected ? "Meteor isn't reachable."
    : mode === "blocked" ? "This print isn't under Meteor control, so there's no safe moment to spit. Pause it with the printhead over the spittoon."
    : canAttest && !attested ? "The controller isn't connected, so the operator can't see the printhead. Connect it, or check by eye that the head is over the spittoon and tick the box below."
    : !controller && !canAttest ? "Connect the MachineMotion controller so the operator can see where the printhead is."
    : parking && !armed ? "ARM the printer so it can drive the printhead to the spittoon."
    : !parking && mode !== "queue" && !atSpit ? `Move the printhead over the spittoon (${tel?.spittoon_mm?.toFixed(0) ?? "?"} mm) or tick “park first”.`
    : cleaning ? "A clean is running." : null;

  const countOk = count != null && count >= 1 && count <= 65535;
  const spitHzOk = spitHz == null || (spitHz >= 82 && spitHz <= 100000);
  const cleanOk = cleanS != null && cleanS >= 0.1 && cleanS <= 120 && (cleanHz == null || (cleanHz >= 82 && cleanHz <= 100000));
  const effCleanHz = cleanHz ?? baseHz;
  const [wf] = useWaveformReport();
  const maxHz = wf?.print_max_hz ?? null;
  const [ocOk, setOcOk] = useState(false);
  const cleanOver = maxHz != null && effCleanHz > maxHz && !ocOk;

  const doSpit = () => (saveQuickDefaults(quickStore, { spitCount: count! }), run(mode === "queue" ? "Queue spit" : "Spit", () => api.meteorSpit({
    count: count!, pcc: target.pcc, hdc: target.hdc, freq_hz: spitHz, park: parking,
    confirm_during_print: mode === "queue" || mode === "paused", operator_confirms_position: attested,
  }), (r) => {
    const x = r as MeteorSpitResult;
    onChanged?.();
    return x.queued ? `Queued ×${fmtInt(x.count ?? 0)} — fires the next time the printhead stops over the spittoon.`
      : `Spat ×${fmtInt(x.count ?? 0)} on ${target.label.toLowerCase()} at ${x.position_mm?.toFixed(1)} mm.`;
  }));
  const doClean = () => (saveQuickDefaults(quickStore, { cleanS: cleanS!, cleanHz: effCleanHz }), run("Clean", () => api.meteorClean({
    duration_s: cleanS!, freq_hz: effCleanHz, pcc: target.pcc, hdc: target.hdc, park: parking, confirm_during_print: mode === "paused", confirm_overclock: ocOk,
    operator_confirms_position: attested,
  }), () => { onChanged?.(); return `Cleaning ${target.label.toLowerCase()} for ${cleanS} s at ${fmtInt(effCleanHz)} Hz…`; }));

  const spitLabel = mode === "queue" ? "Queue spit" : parking ? "Park & spit" : "Spit";
  const spitConfirm = mode === "queue" ? "Print running — spit at the next spittoon stop?" : mode === "paused" ? "Print paused — spit now?"
    : attested ? `Spit ×${count ?? "?"} on ${target.label.toLowerCase()} here?` : null;
  const pct = clean ? Math.min(100, (100 * clean.fired) / Math.max(1, clean.total)) : 0;

  return (
    <>
      <div className="mtr-checks">
        {checks.map(([label, ok]) => <span key={label} className={`mtr-check ${ok ? "ok" : "bad"}`}>{ok ? "✓" : "✗"} {label}</span>)}
      </div>
      {blockedWhy && <div className="mtr-why">{blockedWhy}</div>}
      {!compact && mode === "idle" && controller && posKnown && !atSpit && (
        <div className="mtr-banner" style={{ marginTop: 0, marginBottom: 14 }}>
          Printhead is at {tel!.printhead_mm!.toFixed(1)} mm; the spittoon is set to {tel?.spittoon_mm?.toFixed(1) ?? "—"} mm.
          <ConfirmButton label="Set spittoon here" yes="Set"
            confirm={`Make ${tel!.printhead_mm!.toFixed(1)} mm the spittoon? Automatic spits will park here too.`}
            onConfirm={() => run("Set spittoon", () => api.setPrintSettings({ purge_position_mm: Math.round(tel!.printhead_mm! * 10) / 10 }).then(() => onChanged?.()),
              () => `Spittoon set to ${tel!.printhead_mm!.toFixed(1)} mm (print settings → purge position).`)} />
        </div>
      )}

      <div className="mtr-fields">
        {!compact && targets.length > 1 && (
          <Field label="Head">
            <select value={targetIdx} onChange={(e) => setTargetIdx(Number(e.target.value))}>
              {targets.map((t, i) => <option key={t.label} value={i}>{t.label}</option>)}
            </select>
          </Field>
        )}
        {canAttest && (
          <label className="row" style={{ paddingBottom: 8, color: "var(--warn)" }} title="Only when the controller is not connected. Logged with every spit.">
            <input type="checkbox" checked={byEye} onChange={(e) => setByEye(e.target.checked)} /> I've checked: the printhead is over the spittoon
          </label>
        )}
        {mode === "idle" && !canAttest && (
          <label className="row" style={{ paddingBottom: 8 }} title="Drive the printhead to the spittoon (the print plan's purge position) first.">
            <input type="checkbox" checked={park} onChange={(e) => setPark(e.target.checked)} /> park first
          </label>
        )}
      </div>

      <div className={compact ? "" : "mtr-sect"}>
        {!compact && <div className="t">Spit <span>fire every nozzle a set number of times</span></div>}
        <div className="mtr-fields">
          <Field label="Spits per nozzle"><NumIn value={count} onChange={(v) => { setCount(v); if (v != null) saveQuickDefaults(quickStore, { spitCount: v }); }} min={1} max={65535} /></Field>
          {!compact && <Field label="Frequency (Hz)" title="Blank = the current spit/tickle frequency"><NumIn value={spitHz} onChange={setSpitHz} min={82} max={100000} placeholder={String(baseHz)} /></Field>}
          <div className="mtr-calc">≈ {(spitDurationS(count ?? 0, spitHz ?? baseHz) * 1000).toFixed(0)} ms</div>
          <ConfirmButton tone="primary" label={spitLabel} confirm={spitConfirm} yes="Spit"
            disabled={!countOk || !spitHzOk || blockedWhy != null || res?.kind === "busy"} onConfirm={doSpit} />
        </div>
      </div>

      {!compact && (
        <div className="mtr-sect">
          <div className="t">Clean <span>continuous spitting for a set time</span></div>
          {cleaning && clean ? (
            <>
              <div className="mtr-fields">
                <div className="mtr-calc" style={{ paddingBottom: 0 }}>
                  {clean.target} · {clean.duration_s} s at {fmtInt(clean.freq_hz)} Hz · {fmtInt(clean.fired)} / {fmtInt(clean.total)} fires
                </div>
                <button className="mtr-btn danger" onClick={() => run("Cancel clean", api.meteorCleanCancel, () => "Cancelling — stops within about a second.")}>Cancel</button>
              </div>
              <div className="mtr-progress"><i style={{ width: `${pct}%` }} /></div>
            </>
          ) : (
            <div className="mtr-fields">
              <Field label="Time (s)"><NumIn value={cleanS} onChange={(v) => { setCleanS(v); if (v != null) saveQuickDefaults(quickStore, { cleanS: v }); }} min={0.1} max={120} step={0.5} /></Field>
              <Field label="Frequency (Hz)" title="Blank = the current spit/tickle frequency"><NumIn value={cleanHz} onChange={(v) => { setCleanHz(v); setOcOk(false); }} min={82} max={100000} placeholder={String(baseHz)} /></Field>
              <div className="mtr-calc">= {fmtInt(cleanFires(cleanS ?? 0, effCleanHz))} fires per nozzle</div>
              <ConfirmButton tone="primary" label={parking ? "Park & clean" : "Start clean"}
                confirm={mode === "paused" ? "Print paused — clean now?" : `Spit for ${cleanS ?? "?"} s on ${target.label.toLowerCase()}?`} yes="Clean"
                disabled={!cleanOk || cleanOver || mode === "queue" || mode === "blocked" || blockedWhy != null || res?.kind === "busy"} onConfirm={doClean} />
            </div>
          )}
          {!cleaning && <OverclockNote compact freqHz={effCleanHz} maxHz={maxHz} confirmed={ocOk} onConfirm={setOcOk}
            onUseLimit={(h) => { setCleanHz(h); setOcOk(false); }} />}
          {mode === "queue" && <div className="mtr-note" style={{ marginTop: 8 }}>Cleaning isn't available while a print runs — pause it first.</div>}
          {clean && !cleaning && clean.state !== "done" && (
            <div className={`mtr-result ${clean.state === "failed" ? "err" : ""}`}>Last clean {clean.state}{clean.error ? `: ${clean.error}` : ""} — {fmtInt(clean.fired)} of {fmtInt(clean.total)} fires.</div>
          )}
        </div>
      )}

      {!compact && <AutoSpitRow />}
      {tel?.pending_spit != null && (
        <div className="mtr-banner">
          Spit ×{fmtInt(tel.pending_spit)} queued for the next spittoon stop.
          <button className="mtr-btn ghost" onClick={() => run("Cancel queued spit", () => api.meteorSpit({ count: 1, confirm_during_print: true, cancel: true }), () => "Queued spit cancelled.")}>Cancel it</button>
        </div>
      )}
      <Result state={res} />
    </>
  );
}
