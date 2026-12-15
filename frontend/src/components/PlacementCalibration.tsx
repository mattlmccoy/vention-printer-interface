import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import type { BedLayout, PlacementStatus } from "../lib/placement.ts";
import type { StatusPayload } from "../lib/telemetry.ts";
import { PlacementOtherWays } from "./PlacementOtherWays.tsx";
import { LAYOUT_NAME, RulerPaperStep, RulerPickStep } from "./RulerSteps.tsx";
import { rulerPrintProblem } from "../lib/ruler.ts";
import type { Call } from "./views/types.ts";

const day = (t: number | null) => (t == null ? "" : new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }));
const cap = (s: string) => s[0].toUpperCase() + s.slice(1);

/** Settings › Calibration › Placement in the cylinder (mockups docs/superpowers/mockups/ruler-placement):
 *  print a ruler on paper taped over the cylinder, tap the number in its middle, save — one saved
 *  placement per bed layout. A ruler waiting to be read (GET /api/placement → ruler) reopens the pick
 *  screen after a reload. The older ways (jog to the edge, type a number) stay under "Other ways". */
export function PlacementCalibration({ status, gates, call }: { status: StatusPayload | null; gates: Gates; call: Call }) {
  const [st, setSt] = useState<PlacementStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [paper, setPaper] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  // A poll that left before a save/cancel/print answered must not bring back the old state.
  const gen = useRef(0);
  const load = () => {
    const g = gen.current;
    api.placement().then((r) => { if (g === gen.current) { setSt(r); setErr(null); } }).catch((e: unknown) => setErr(String(e)));
  };
  const apply = (r: PlacementStatus) => { gen.current += 1; setSt(r); };
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);

  if (!st) return <div className="body"><div className="hint">{err ?? "…"}</div></div>;
  const printing = status?.print.state === "running" || status?.print.state === "paused";

  if (st.ruler) {
    const lay = st.ruler.layout;
    return <RulerPickStep st={st} printing={printing}
      problem={rulerPrintProblem(status?.print.state ?? "", status?.print.reason ?? "")}
      onDone={(r, saved) => { apply(r); setPaper(false); setMsg(r.warning ?? (saved ? `Saved for the ${LAYOUT_NAME[lay]}.` : "Canceled. Nothing was saved.")); }}
      onReprint={() => { gen.current += 1; setPaper(true); load(); }} />;
  }
  if (paper) return <RulerPaperStep st={st} gates={gates} onPrinted={() => { gen.current += 1; setPaper(false); setMsg(null); load(); }} onCancel={() => setPaper(false)} />;

  const layout: BedLayout = st.layout ?? "standard";
  const soft = st.trigger.mode === "software";
  const single = (soft ? st.geometry.edge_gantry_mm : st.geometry.pd_to_edge_mm) != null;
  // Older operators (before 0.56.0) don't report layouts: show the one geometry they have.
  const layouts: Partial<NonNullable<PlacementStatus["layouts"]>> = st.layouts
    ?? { [layout]: { calibrated: single, source: st.geometry.source, saved_at: st.geometry.saved_at } };
  return (
    <div className="body plc-calib">
      <p>The console centers every job in the cylinder by itself. To do that it needs to know where the cylinder is under the printhead.
        Print a ruler on paper once and tap the number in the middle.</p>
      <div className="ruler-layouts">
        {(["standard", "flipped"] as BedLayout[]).map((l) => {
          const s = layouts[l];
          if (!s) return null;
          return (
            <div key={l} className={`ruler-layout${l === layout ? " cur" : ""}`}>
              <b>{cap(LAYOUT_NAME[l])}</b>{l === layout && <span className="tag">in use</span>}
              <div>
                <span className={s.calibrated ? "ok" : "warn"}>● {s.calibrated ? "Calibrated" : "Not calibrated"}</span>
                {s.calibrated && s.source ? <span className="hint"> · {day(s.saved_at)}, {s.source.startsWith("ruler") ? "ruler" : s.source}</span>
                  : l !== layout ? <span className="hint"> · switch to the {LAYOUT_NAME[l]} to calibrate it</span> : null}
              </div>
            </div>
          );
        })}
      </div>
      <div className="row">
        <button className="cta primary" disabled={gates.printActive} onClick={() => { setPaper(true); setMsg(null); }}>Print ruler</button>
        <span className="hint">about a minute · only the printhead moves</span>
      </div>
      {msg && <div className="mtr-result">{msg}</div>}
      <details className="plc-other">
        <summary>Other ways (jog to the edge, type a number)</summary>
        <PlacementOtherWays st={st} setSt={apply} status={status} gates={gates} call={call} />
      </details>
    </div>
  );
}
