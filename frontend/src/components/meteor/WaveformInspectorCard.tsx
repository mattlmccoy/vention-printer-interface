import { useState } from "react";
import { api, type WaveformSlot } from "../../lib/api.ts";
import { OverclockNote, useWaveformReport } from "./Overclock.tsx";
import { Result, useAction } from "./ui.tsx";

const khz = (hz: number | null) => (hz == null ? "—" : `${(hz / 1000).toFixed(hz < 10000 ? 2 : 1)} kHz`);

/** Meteor › Setup: what each waveform slot can do, read from its palette, its name and the local
 *  clock-period list. The highest frequency is what every spit, clean and Unblocker burst is checked
 *  against. */
export function WaveformInspectorCard({ baseHz }: { baseHz: number | null }) {
  const [rep, refresh] = useWaveformReport();
  const [about, setAbout] = useState(false);
  if (rep == null) {
    return (
      <div className="mtr-card">
        <h3>Waveform inspector</h3>
        <div className="mtr-empty">Meteor's config isn't readable from this operator. Open this page on the operator running on the Meteor PC.</div>
      </div>
    );
  }
  const base = baseHz ?? rep.base_freq_hz;
  return (
    <div className="mtr-card">
      <h3>Waveform inspector</h3>
      <p className="mtr-note" style={{ margin: "0 0 6px" }}>
        Each slot's grey levels, drop size, clock and the fastest it can fire. Prints use slot
        {rep.print_slots.length > 1 ? "s" : ""} {rep.print_slots.join(", ")}: limit <b>{khz(rep.print_max_hz)}</b>.
        Spit/tickle base: <b>{base != null ? `${(base / 1000).toFixed(1)} kHz` : "—"}</b>.
      </p>
      {base != null && <OverclockNote freqHz={base} maxHz={rep.print_max_hz}
        onUseLimit={(h) => { void api.meteorTickleFrequency(h).then(refresh); }} />}
      <table className="mtr-table" style={{ width: "100%" }}>
        <thead><tr><th>Slot</th><th>Waveform</th><th>Levels</th><th>Drop</th><th>Clock</th><th>Max</th><th>Sub-pulses/s</th></tr></thead>
        <tbody>
          {rep.slots.map((s) => <SlotRow key={s.slot} s={s} onSaved={refresh} />)}
        </tbody>
      </table>
      <button className="small ghost" style={{ marginTop: 8 }} onClick={() => setAbout(!about)}>{about ? "Hide" : "What these numbers mean"}</button>
      {about && (
        <div className="mtr-note" style={{ marginTop: 8, lineHeight: 1.5 }}>
          <p><b>Levels</b>: how many drop sizes the waveform has (2 = on/off, 7 = six drop sizes plus "no drop"). It comes from the palette file
            beside the waveform; each fire plays one sub-pulse per level.</p>
          <p><b>Clock (SCLK)</b>: the waveform's time step, from Xaar's sheet for that waveform. The file itself is encrypted, so the clock
            comes from a short list kept on this PC (not in the public code). An unknown waveform asks you to enter it.</p>
          <p><b>Max</b> = 900000 ÷ (clock ns × 96 × (levels − 1)) kHz, Xaar's formula. Asking for more doesn't make the head fire faster. It flags
            "overclocking" and may skip fires, so a faster setting can clear <i>fewer</i> nozzles. Fewer levels means a shorter waveform, so it can fire faster.</p>
          <p><b>Sub-pulses/s</b> = max × (levels − 1): how hard the nozzle walls are worked at full drop size. Every waveform lands near 43,000–47,000,
            so a binary waveform's real advantage is that every fire is a full pulse.</p>
          <p><b>Drop</b>: the head size the waveform was made for (6 or 12 pL). A waveform for the other head is flagged by the head itself.</p>
        </div>
      )}
    </div>
  );
}

function SlotRow({ s, onSaved }: { s: WaveformSlot; onSaved: () => void }) {
  const [sclk, setSclk] = useState("");
  const [res, run] = useAction();
  const save = () => run("Save clock", () => api.meteorWaveformSpecs({ id: s.id!, sclk_ns: Number(sclk), source: "entered on the Meteor page" }).then(onSaved),
    () => `Clock for ${s.id} saved.`);
  return (
    <>
      <tr style={s.printing ? { fontWeight: 600 } : undefined}>
        <td className="num">#{s.slot}{s.printing ? " · print" : ""}</td>
        <td title={s.name}>{s.id ?? s.name}</td>
        <td className="num" title={s.palette ? `palette (grey 0–7 → head code): ${s.palette.join(", ")}` : "no palette file"}>{s.levels ?? "—"}</td>
        <td className="num">{s.drop_class ? `${s.drop_class} pL` : "—"}</td>
        <td className="num" title={s.sclk_source ?? undefined}>{s.sclk_ns ? `${s.sclk_ns} ns` : "—"}</td>
        <td className="num">{khz(s.max_hz)}</td>
        <td className="num">{s.subdrop_rate_hz ? Math.round(s.subdrop_rate_hz).toLocaleString("en-US") : "—"}</td>
      </tr>
      {(s.warnings.length > 0 || (s.max_hz == null && s.id)) && (
        <tr><td />
          <td colSpan={6} style={{ fontSize: 12 }}>
            {s.warnings.map((w) => <div key={w} style={{ color: "var(--warn)" }}>{w}</div>)}
            {s.max_hz == null && s.id && (
              <span className="row" style={{ gap: 6, marginTop: 4 }}>
                clock for {s.id}: <input type="number" min={50} max={2000} style={{ width: 80 }} value={sclk} onChange={(e) => setSclk(e.target.value)} placeholder="ns" />
                <button className="small" disabled={!(Number(sclk) >= 50)} onClick={save}>Save</button>
                <Result state={res} />
              </span>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
