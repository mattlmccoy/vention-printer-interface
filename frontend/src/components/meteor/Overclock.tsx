import { useEffect, useState } from "react";
import { api, type WaveformReport } from "../../lib/api.ts";
import { overclockNote } from "../../lib/unblocker.ts";

// One read per page load is enough (the cfg changes only with a MetPrint restart); refresh() rereads.
let cached: Promise<WaveformReport | null> | null = null;
const listeners = new Set<(r: WaveformReport | null) => void>();
function load(force = false): Promise<WaveformReport | null> {
  if (!cached || force) {
    cached = api.meteorWaveforms().catch(() => null);  // 404 = cfg not readable here: no claims
    void cached.then((r) => listeners.forEach((f) => f(r)));
  }
  return cached;
}

/** The waveform inspector's report (null = not readable from this operator). */
export function useWaveformReport(): [WaveformReport | null, () => void] {
  const [rep, setRep] = useState<WaveformReport | null>(null);
  useEffect(() => {
    listeners.add(setRep);
    void load().then(setRep);
    return () => { listeners.delete(setRep); };
  }, []);
  return [rep, () => { void load(true); }];
}

/** Highest frequency at or under the limit, rounded down to 100 Hz. */
export const underLimitHz = (maxHz: number) => Math.floor(maxHz / 100) * 100;

/** Red explanation of an overclocked frequency: what, why, what it means, what to do. With
 *  ``onConfirm`` it offers an informed override; with ``onUseLimit`` a one-click fix. */
export function OverclockNote({ freqHz, maxHz, confirmed, onConfirm, onUseLimit, compact = false }: {
  freqHz: number; maxHz: number | null; confirmed?: boolean; onConfirm?: (v: boolean) => void;
  onUseLimit?: (hz: number) => void; compact?: boolean;
}) {
  const [open, setOpen] = useState(!compact);
  const n = overclockNote(freqHz, maxHz);
  if (!n || maxHz == null) return null;
  return (
    <div role="alert" style={{ border: "1px solid var(--err)", borderRadius: "var(--radius)", padding: "8px 10px", margin: "6px 0 10px",
      background: "color-mix(in srgb, var(--err) 8%, transparent)", fontSize: 13, lineHeight: 1.45 }}>
      <b style={{ color: "var(--err)" }}>{n.title}.</b>{" "}
      {compact && <button className="small ghost" onClick={() => setOpen(!open)}>{open ? "less" : "why?"}</button>}
      {open && <>
        <p style={{ margin: "6px 0 0" }}><b>Why:</b> {n.why}</p>
        <p style={{ margin: "4px 0 0" }}><b>What it means:</b> {n.means}</p>
        <p style={{ margin: "4px 0 0" }}><b>What to do:</b> {n.fix}</p>
      </>}
      <div className="row" style={{ gap: 10, marginTop: 6, alignItems: "center", flexWrap: "wrap" }}>
        {onUseLimit && <button className="small" onClick={() => onUseLimit(underLimitHz(maxHz))}>Use {(underLimitHz(maxHz) / 1000).toFixed(1)} kHz</button>}
        {onConfirm && (
          <label className="row" style={{ gap: 6 }}>
            <input type="checkbox" checked={Boolean(confirmed)} onChange={(e) => onConfirm(e.target.checked)} />
            Run above the limit anyway (fires may be skipped)
          </label>
        )}
      </div>
    </div>
  );
}
