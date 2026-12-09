import { useState } from "react";
import { api } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import { checkStatusText, mergeMissing, type NozzleCheckResult } from "../lib/nozzle_check.ts";

/** Analysis › Nozzle check: 1) make a ladder test job (every nozzle prints its own dash), 2) after
 *  printing it, read this run's bed photo for missing dashes, 3) add those nozzles to Meteor's
 *  missing-nozzle list (merged with what's there, never replacing it). */
export function NozzleCheckCard({ run, gates }: { run: string; gates: Gates }) {
  const [first, setFirst] = useState("1");
  const [last, setLast] = useState("2000");
  const [folder, setFolder] = useState("");
  const [made, setMade] = useState<string | null>(null);
  const [res, setRes] = useState<NozzleCheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [armed, setArmed] = useState(false);

  const make = () => {
    setBusy(true); setMsg(null);
    api.nozzleCheckJob(Number(first) || 1, Number(last) || 2000)
      .then((r) => { setMade(r.folder); setFolder(r.folder); })
      .catch((e) => setMsg(String(e.message ?? e))).finally(() => setBusy(false));
  };
  const analyze = () => {
    setBusy(true); setMsg(null); setArmed(false);
    api.nozzleCheck(run, folder).then(setRes).catch((e) => setMsg(String(e.message ?? e))).finally(() => setBusy(false));
  };
  const apply = async () => {
    if (!res?.meteor_list) return;
    setBusy(true); setMsg(null);
    try {
      const cal = await api.meteorCalibration();
      const cur = ((cal as unknown as { MissingNozzles?: Record<string, string> }).MissingNozzles ?? {})["1"] ?? "";
      const { list, added } = mergeMissing(cur, res.meteor_list);
      await api.meteorSetCalibration({ MissingNozzles: { "1": list } }, gates.printActive);
      setMsg(`Added ${added} nozzle${added === 1 ? "" : "s"} to Meteor's missing-nozzle list (plane 1). Meteor now compensates with neighbouring nozzles.`);
    } catch (e) {
      setMsg(String((e as Error).message ?? e));
    } finally {
      setBusy(false); setArmed(false);
    }
  };

  return (
    <div className="card">
      <h3>Nozzle check — which nozzles didn't fire</h3>
      <div className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>
        1. Make a ladder test job (every nozzle prints its own 2 mm dash). 2. Print it as one layer with the pre-jet photo on. 3. Check that run here and add the dead nozzles to Meteor.
      </div>
      <div className="chart-controls">
        <span className="hint" style={{ marginTop: 0 }}>nozzles</span>
        <input type="number" min={1} max={2000} value={first} onChange={(e) => setFirst(e.target.value)} style={{ width: 70 }} />
        <span className="hint" style={{ marginTop: 0 }}>to</span>
        <input type="number" min={1} max={2000} value={last} onChange={(e) => setLast(e.target.value)} style={{ width: 70 }} />
        <button className="cta sm" disabled={!gates.reachable || busy} onClick={make}>Make test job</button>
        {made && <span className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>made {made}: select it in Job and print one layer</span>}
      </div>
      <div className="chart-controls">
        <span className="hint" style={{ marginTop: 0 }}>ladder job folder</span>
        <input type="text" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="…_NOZZLECHECK_1-2000" style={{ width: 240 }} />
        <button className="cta primary sm" disabled={!gates.reachable || !folder || busy} onClick={analyze}>{busy ? "checking…" : "Check this run"}</button>
      </div>
      {res && (
        <div className="grid-gap" style={{ marginTop: 8 }}>
          <b style={{ color: res.status === "ok" ? ((res.missing?.length ?? 0) ? "var(--warn)" : "var(--live)") : undefined }}>{checkStatusText(res)}</b>
          {res.status === "ok" && (
            <span className="hint" style={{ marginTop: 0, textTransform: "none", letterSpacing: 0 }}>
              layer {res.layer} · dashes {res.spacing_px} px apart · ladder fit {Math.round((res.alignment_iou ?? 0) * 100)}%
              {res.used_pre_jet ? "" : " · no pre-jet photo (less reliable)"}
              {(res.unreadable_steps?.length ?? 0) > 0 ? ` · ${res.unreadable_steps!.length} step(s) unreadable` : ""}
            </span>
          )}
          {res.status === "ok" && (res.missing?.length ?? 0) > 0 && (
            armed
              ? <span className="mtr-confirm">Add {res.missing!.length} nozzle(s) to Meteor's list?
                  <button className="cta primary sm" disabled={busy} onClick={apply}>Yes, add</button>
                  <button className="cta sm" onClick={() => setArmed(false)}>Cancel</button></span>
              : <button className="cta sm" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={() => setArmed(true)}>Add to Meteor's missing-nozzle list…</button>
          )}
        </div>
      )}
      {msg && <div className="hint" style={{ textTransform: "none", letterSpacing: 0 }}>{msg}</div>}
    </div>
  );
}
