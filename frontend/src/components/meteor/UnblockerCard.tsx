import { useEffect, useRef, useState } from "react";
import { api, type MeteorCalibration, type MeteorCfg, type UnblockerStatus, type WaveformReport, type WaveformSlot } from "../../lib/api.ts";
import { parseVoltages } from "../../lib/meteor.ts";
import {
  AGITATE_MAX_HZ, agitateHz, burstFires, burstProblem, inkEstimate, pairWaveformFiles, unblockSummary, UNBLOCKER_PRESETS, voltageSteps, type Preset,
} from "../../lib/unblocker.ts";
import { underLimitHz, useWaveformReport } from "./Overclock.tsx";
import { ConfirmButton, Field, NumIn, Result, useAction } from "./ui.tsx";

const STATE_TEXT: Record<UnblockerStatus["state"], string> = {
  idle: "ready", running: "running", done: "finished", stopped: "stopped", aborted: "stopped for safety", failed: "didn't run",
};

/** The slot a preset should use: 0 (= the print waveform) or the first library slot with its levels. */
function presetSlot(p: Preset, slots: WaveformSlot[]): number | null {
  if (p.slotKind === "print") return 0;
  const want = p.slotKind === "binary" ? 2 : 3;
  return slots.find((s) => !s.printing && s.levels === want && s.found)?.slot ?? null;
}

/** Meteor › Nozzles: one press of UNBLOCK (Matt 2026-12-17: binary waveform, ~44 kHz, each head at
 *  its own limit, everything put back) + Load waveform. The hand-tuned program and Agitate fold away
 *  under Advanced. */
export function UnblockerCard({ cal, cfg, busy, bare = false }: { cal: MeteorCalibration | null; cfg: MeteorCfg | null; busy: boolean; bare?: boolean }) {
  const [rep, refresh] = useWaveformReport();
  const [st, setSt] = useState<UnblockerStatus | null>(null);
  const [res, run] = useAction();
  const [adv, setAdv] = useState(false);
  const running = st?.state === "running";
  const poll = () => api.meteorUnblocker().then(setSt).catch(() => setSt(null));
  useEffect(() => { void poll(); const id = window.setInterval(poll, running ? 700 : 4000); return () => window.clearInterval(id); }, [running]);
  // The waveform UNBLOCK uses: the server's pick (named in the waveform specs), else the first binary slot.
  const binary = (rep?.unblock_slot != null ? rep.slots.find((s) => s.slot === rep.unblock_slot) : null)
    ?? rep?.slots.find((s) => !s.printing && s.found && s.levels === 2 && s.max_hz != null) ?? null;
  const caps = (cfg?.head_drivers ?? []).filter((d) => d.used).map((d) => d.drive?.max_head_voltage).filter((v): v is number => v != null);
  const summary = unblockSummary(binary ? { slot: binary.slot, id: binary.id, maxHz: binary.max_hz!, cap: caps.length ? Math.min(...caps) : null } : null);
  const fileRef = useRef<HTMLInputElement>(null);
  const load = (files: FileList | null) => {
    if (!files?.length) return;
    const list = Array.from(files);
    const pair = pairWaveformFiles(list.map((f) => f.name));
    if (pair.error) { void run("Load waveform", () => Promise.reject(new Error(pair.error!))); return; }
    void run("Load waveform", async () => {
      const txt = await list[pair.txt!].text();
      const plt = pair.plt != null ? await list[pair.plt].text() : null;
      const r = await api.meteorInstallWaveform({ name: list[pair.txt!].name, txt, plt });
      refresh();
      return r;
    }, (r) => {
      const x = r as { slot: number; restart_required: boolean };
      return x.restart_required ? `Loaded into slot #${x.slot}. Restart MetPrint once (Setup › Waveforms › Restart now) so Meteor can use it.` : `Already loaded in slot #${x.slot}.`;
    });
    if (fileRef.current) fileRef.current.value = "";
  };
  const body = (<>
      {st?.pending_restore && !running && (
        <div className="mtr-banner" style={{ borderColor: "var(--err)" }}>
          Head voltage wasn't put back{st.restore_error ? ` (${st.restore_error})` : ""}.
          <ConfirmButton label="Restore voltages" yes="Restore" confirm="Put the saved head voltages back now?"
            onConfirm={() => run("Restore voltages", () => api.meteorUnblockerRestore().then(setSt), () => "Voltages restored.")} />
        </div>
      )}
      <div className="row" style={{ gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        {running
          ? <button className="mtr-btn danger" onClick={() => run("Stop", () => api.meteorUnblockerStop().then(setSt), () => "Stopping after this burst.")}>STOP · {st?.phase ? "restarting MetPrint…" : `burst ${st?.bursts_done ?? 0}/${st?.program?.bursts ?? 5}`}</button>
          : <ConfirmButton tone="primary" label="UNBLOCK" yes="Unblock" disabled={busy || !binary}
              confirm="Ink supply on and flowing? The printhead parks over the spittoon, then fires 5 bursts. Stops at 45 °C; voltage and waveform go back after."
              onConfirm={() => run("Unblock", () => api.meteorUnblock().then(setSt), () => "Started: the head parks, then 5 bursts.")} />}
        <button className="mtr-btn ghost" disabled={busy || running} onClick={() => fileRef.current?.click()}>Load waveform…</button>
        <button className="mtr-btn ghost" disabled={busy || running} title="Install every waveform in the shared library (shared settings › waveforms) into free Meteor slots"
          onClick={() => run("Install library", () => api.meteorInstallLibrary().then((r) => { refresh(); return r; }), (r) => {
            const x = r as { installed: string[]; no_slot: string[] };
            return x.installed.length ? `Installed ${x.installed.length} waveform${x.installed.length === 1 ? "" : "s"}. UNBLOCK restarts MetPrint itself the first time it needs one.${x.no_slot.length ? ` ${x.no_slot.length} didn't fit (no free slot).` : ""}`
              : "Library already installed.";
          })}>Install library</button>
        <input ref={fileRef} type="file" multiple accept=".txt,.plt" hidden onChange={(e) => load(e.target.files)} />
      </div>
      <div className="mtr-note" style={{ marginTop: 6 }}>
        {summary ?? "No binary waveform installed yet: press Install library (or Load waveform…)."}
        {rep?.library?.restart_required && summary ? " · first press restarts MetPrint (~30 s) to load it" : ""}
      </div>
      {st && st.state !== "idle" && st.state !== "running" && (
        <div className={`mtr-result ${st.state === "failed" || st.state === "aborted" ? "err" : ""}`}>
          Last run {STATE_TEXT[st.state]}: {st.bursts_done ?? 0}/{st.program?.bursts ?? "?"} bursts{st.reason ? `. ${st.reason}` : ""}{st.restored === true ? ". Voltage put back." : ""}
        </div>
      )}
      <Result state={res} />
      <button className="small ghost" style={{ marginTop: 6 }} onClick={() => setAdv(!adv)}>{adv ? "▾ Advanced" : "▸ Advanced"}</button>
      {adv && <AdvancedUnblocker cal={cal} cfg={cfg} busy={busy} st={st} setSt={setSt} rep={rep} />}
  </>);
  return bare
    ? <div className="mtr-sect"><div className="t">Unblock <span>Bursts of spits on every nozzle with a binary waveform at its fastest rate and each head at its voltage limit, to clear blocked nozzles. Stops at 45 °C; voltage, frequency and waveform go back after.</span></div>{body}</div>
    : <div className="mtr-card"><h3>Unblocker</h3>{body}</div>;
}

function AdvancedUnblocker({ cal, cfg, busy, st, setSt, rep }: {
  cal: MeteorCalibration | null; cfg: MeteorCfg | null; busy: boolean;
  st: UnblockerStatus | null; setSt: (s: UnblockerStatus) => void; rep: WaveformReport | null;
}) {
  const [preset, setPreset] = useState<Preset>(UNBLOCKER_PRESETS[0]);
  const [slot, setSlot] = useState<number>(0);
  const [freq, setFreq] = useState<number | null>(preset.freqHz);
  const [burstS, setBurstS] = useState<number | null>(1.4);
  const [restS, setRestS] = useState<number | null>(5);
  const [bursts, setBursts] = useState<number | null>(5);
  const [volts, setVolts] = useState<number | null>(null);  // null = leave the voltage
  const [ink, setInk] = useState(false);
  const [res, run] = useAction();
  const running = st?.state === "running";

  const slots = rep?.slots ?? [];
  const slotInfo = slot === 0 ? null : slots.find((s) => s.slot === slot) ?? null;
  const maxHz = slot === 0 ? rep?.print_max_hz ?? null : slotInfo?.max_hz ?? null;
  const levels = slot === 0 ? Math.min(...slots.filter((s) => s.printing).map((s) => s.levels ?? 7)) : slotInfo?.levels ?? null;
  const hv = (cal?.HeadVoltages ?? {}) as Record<string, Record<string, string>>;
  const printV = Object.values(hv).flatMap((h) => Object.values(h)).map((x) => parseVoltages(x)[0]).find((v) => v != null) ?? null;
  const used = (cfg?.head_drivers ?? []).filter((d) => d.used);
  const caps = used.map((d) => d.drive?.max_head_voltage).filter((v): v is number => v != null);
  const cap = caps.length ? Math.min(...caps) : null;
  const steps = printV != null ? voltageSteps(printV, cap) : [];

  const pick = (p: Preset) => {
    setPreset(p);
    setFreq(p.freqHz);
    setSlot(presetSlot(p, slots) ?? -1);
    setVolts(null);
  };
  const fires = burstFires(burstS ?? 0, freq ?? 0);
  const problem = slot < 0 ? null : burstProblem(burstS ?? 0, freq ?? 0, maxHz);
  const perBurst = inkEstimate(fires, levels, rep?.head_drop_class ?? 6);
  const n = bursts ?? 0;
  const inkText = perBurst.lo === perBurst.hi
    ? `${(perBurst.lo * n).toFixed(1)} mL in all (${perBurst.lo.toFixed(2)} mL a burst)`
    : `${(perBurst.lo * n).toFixed(1)}–${(perBurst.hi * n).toFixed(1)} mL in all: which drop size a spit fires isn't documented, so it's a range`;
  const canStart = !busy && !running && slot >= 0 && problem == null && ink && freq != null && burstS != null && restS != null && n >= 1;
  const totalS = n * (burstS ?? 0) + Math.max(0, n - 1) * (restS ?? 0);

  const start = () => run("Start unblocker", () => api.meteorUnblockerStart({
    slot, freq_hz: freq!, burst_s: burstS!, rest_s: restS!, bursts: n, voltage: volts, ink_flowing: ink,
  }).then(setSt), () => "Unblocker running: watch the head temperature.");

  return (
    <div style={{ marginTop: 8 }}>
      <div className="mtr-note" style={{ marginBottom: 8 }}>Hand-tuned program: pick a preset, waveform, frequency and voltage step. Same safety stops and restore as UNBLOCK.</div>
      <div className="row" style={{ gap: 6, flexWrap: "wrap", marginBottom: 6 }}>
        {UNBLOCKER_PRESETS.map((p) => (
          <button key={p.key} className={`small ${p.key === preset.key ? "" : "ghost"}`} disabled={running} onClick={() => pick(p)}>{p.label}</button>
        ))}
      </div>
      <div className="mtr-note" style={{ marginBottom: 10 }}>{preset.why}</div>
      {slot < 0 && (
        <div className="mtr-why">No {preset.slotKind === "binary" ? "2-level" : "3-level"} library waveform in a cfg slot yet. Add one in Setup › Waveforms
          (with its .plt file beside it), restart MetPrint, then enter its clock in the waveform inspector.</div>
      )}

      <div className="mtr-fields">
        <Field label="Waveform" title="Print waveform = what the heads print with (no restart). A library slot is loaded only for these spits.">
          <select value={slot} disabled={running} onChange={(e) => setSlot(Number(e.target.value))}>
            <option value={0}>print waveform{rep?.print_slots.length ? ` (#${rep.print_slots.join(", #")})` : ""}</option>
            {slots.filter((s) => !s.printing).map((s) => <option key={s.slot} value={s.slot}>#{s.slot} {s.id ?? s.name} · {s.levels ?? "?"} levels</option>)}
            {slot < 0 && <option value={-1}>— none —</option>}
          </select>
        </Field>
        <Field label="Frequency (Hz)" title={maxHz != null ? `This waveform's limit: ${Math.round(maxHz).toLocaleString("en-US")} Hz` : "limit unknown"}>
          <NumIn value={freq} onChange={setFreq} min={82} max={100000} width={90} />
        </Field>
        <Field label="Burst (s)"><NumIn value={burstS} onChange={setBurstS} min={0.05} max={10} step={0.1} width={70} /></Field>
        <Field label="Rest (s)" title="Ink flow cools the head between bursts"><NumIn value={restS} onChange={setRestS} min={0} max={120} step={0.5} width={70} /></Field>
        <Field label="Bursts"><NumIn value={bursts} onChange={setBursts} min={1} max={50} width={60} /></Field>
      </div>
      {maxHz != null && freq != null && freq <= maxHz && (
        <div className="mtr-calc">{fires.toLocaleString("en-US")} fires a burst · limit {(maxHz / 1000).toFixed(2)} kHz{maxHz >= 1 ? ` (${Math.round((100 * freq) / maxHz)}% of it)` : ""} · about {Math.round(totalS)} s</div>
      )}
      {problem && <div className="mtr-why" style={{ color: "var(--err)" }}>{problem}{maxHz != null && freq != null && freq > maxHz && (
        <> <button className="small" onClick={() => setFreq(underLimitHz(maxHz))}>Use {(underLimitHz(maxHz) / 1000).toFixed(1)} kHz</button></>)}</div>}

      <div className="mtr-sect">
        <div className="t">Head voltage <span>step up only if the nozzle check still shows dead nozzles after the last step</span></div>
        <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
          <button className={`small ${volts == null ? "" : "ghost"}`} disabled={running} onClick={() => setVolts(null)}>leave as is{printV != null ? ` (${printV} V)` : ""}</button>
          {preset.raiseVoltage && steps.slice(1).map((v) => (
            <button key={v} className={`small ${volts === v ? "" : "ghost"}`} disabled={running} onClick={() => setVolts(v)}>
              {v} V{v === cap ? " (limit)" : ""}
            </button>
          ))}
        </div>
        <div className="mtr-note" style={{ marginTop: 6 }}>
          More voltage drives each nozzle harder, which pushes the blockage harder but also heats the head more. The limit
          {cap != null ? ` (${cap} V)` : ""} keeps every ASIC at or under 29 V once its row offset and trim are added. Xaar gives no voltage for
          library waveforms, so start a new waveform at the print voltage. The voltage goes back when the run ends.
        </div>
      </div>

      <div className="mtr-sect">
        <div className="mtr-calc">Ink into the spittoon: {inkText}. Check the spittoon can hold it.</div>
        <label className="row" style={{ gap: 6, marginTop: 6 }}>
          <input type="checkbox" checked={ink} onChange={(e) => setInk(e.target.checked)} />
          The ink supply is on and flowing. The ink cools the head; firing it dry overheats it.
        </label>
      </div>

      <div className="mtr-btns">
        {running
          ? <button className="mtr-btn danger" onClick={() => run("Stop unblocker", () => api.meteorUnblockerStop().then(setSt), () => "Stopping after this burst.")}>Stop</button>
          : <ConfirmButton tone="primary" label="Start" yes="Start" disabled={!canStart}
              confirm={`Run ${n} burst${n === 1 ? "" : "s"} of ${fires.toLocaleString("en-US")} fires at ${((freq ?? 0) / 1000).toFixed(1)} kHz${volts != null ? `, ${volts} V` : ""}? The printhead must be stopped over the spittoon.`}
              onConfirm={start} />}
        {busy && <span className="mtr-note">Not while a print is in progress.</span>}
      </div>
      <Result state={res} />

      <AgitateRow busy={busy} maxHz={rep?.print_max_hz ?? null} />
    </div>
  );
}

/** Agitate: idle tickle (sub-jetting pulses that keep the ink in the nozzles moving without firing
 *  drops) at 5 kHz or less, Xaar's limit for heat. Tickle and spits share one frequency setting. */
function AgitateRow({ busy, maxHz }: { busy: boolean; maxHz: number | null }) {
  const [hz, setHz] = useState<number | null>(AGITATE_MAX_HZ);
  const [res, run] = useAction();
  const on = () => run("Agitate on", async () => {
    await api.meteorTickleFrequency(agitateHz(hz ?? AGITATE_MAX_HZ), busy);
    await api.meteorTickle(true, busy);
  }, () => `Agitating at ${agitateHz(hz ?? AGITATE_MAX_HZ).toLocaleString("en-US")} Hz.`);
  const off = () => run("Agitate off", () => api.meteorTickle(false, busy), () => "Agitate off (the spit frequency stays where it is).");
  return (
    <div className="mtr-sect">
      <div className="t">Agitate <span>keep the ink in the nozzles moving between jobs</span></div>
      <div className="mtr-fields">
        <Field label="Tickle (Hz)" title={`At most ${AGITATE_MAX_HZ} Hz`}><NumIn value={hz} onChange={setHz} min={82} max={AGITATE_MAX_HZ} width={80} /></Field>
        <button className="mtr-btn" onClick={on}>On</button>
        <button className="mtr-btn ghost" onClick={off}>Off</button>
      </div>
      <div className="mtr-note" style={{ marginTop: 6 }}>
        Idle tickle pulses the nozzles without firing drops, so ink keeps moving and is less likely to dry and cake. Xaar's manual caps it at
        5 kHz because it heats the head. It shares the spit frequency, so spits also run at this rate while it's on, which is safely under
        the print waveform's {maxHz != null ? `${(maxHz / 1000).toFixed(2)} kHz ` : ""}limit.
      </div>
      <Result state={res} />
    </div>
  );
}
