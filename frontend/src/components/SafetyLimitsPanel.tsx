import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { cleanNum } from "../lib/format.ts";
import { limitRows, limitsPatch, type LimitEdits, type LimitRow } from "../lib/safety_limits.ts";
import { NumberField } from "./NumberField.tsx";

/** Per-axis speed/acceleration limits. Every jog and print phase is clamped to these (a print speed
 *  above the limit snaps back to it); each value is bounded by the operator's hard cap. Saved on
 *  this computer's operator, applied at the next move / print start. */
export function SafetyLimitsPanel({ locked, onSaved }: { locked: string | null; onSaved?: (raw: Record<string, unknown>) => void }) {
  const [rows, setRows] = useState<LimitRow[] | null>(null);
  const [edits, setEdits] = useState<LimitEdits>({});
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => api.limits().then((r) => { setRows(limitRows(r)); setEdits({}); }).catch((e) => { setRows([]); setMsg(`couldn't read the limits: ${e instanceof Error ? e.message : e}`); });
  useEffect(() => { load(); }, []);
  if (rows === null) return <div className="hint">loading limits…</div>;
  if (rows.length === 0) return <div className="lock" style={{ marginTop: 0 }}>{msg ?? "The operator didn't report its limits."}</div>;

  const patch = limitsPatch(rows, edits);
  const dirty = Object.keys(patch).length > 0;
  const edit = (axis: number, k: "speed" | "accel", v: number) => setEdits((e) => ({ ...e, [String(axis)]: { ...e[String(axis)], [k]: v } }));
  const save = () => {
    setMsg(null);
    api.setLimits(patch).then((r) => { setRows(limitRows(r)); setEdits({}); setMsg("saved — applies to the next move and print start"); onSaved?.(r); })
      .catch((e) => setMsg(`save failed: ${e instanceof Error ? e.message : e}`));
  };
  return (
    <div className="grid-gap">
      {locked && <div className="lock" style={{ marginTop: 0 }}>{locked}</div>}
      <div className="hint" style={{ marginTop: 0 }}>Every jog and print speed is clamped to these. A print speed above the limit snaps back to it, so raise the limit first. Each value can't exceed the hard cap shown.</div>
      <div className="lim-list">
        {rows.map((r) => {
          const e = edits[String(r.axis)] ?? {};
          return (
            <div key={r.axis} className="lim-axis">
              <span className="lim-name">{r.name}</span>
              <label className="lim-f">speed <NumberField value={e.speed ?? r.speed} disabled={!!locked} style={{ width: 72 }} onChange={(v) => edit(r.axis, "speed", v)} /> mm/s <span className="hint">≤ {cleanNum(r.speedCap)}</span></label>
              <label className="lim-f">accel <NumberField value={e.accel ?? r.accel} disabled={!!locked} style={{ width: 72 }} onChange={(v) => edit(r.axis, "accel", v)} /> mm/s² <span className="hint">≤ {cleanNum(r.accelCap)}</span></label>
            </div>
          );
        })}
      </div>
      <div className="row" style={{ gap: 8 }}>
        <button className="cta sm primary" disabled={!!locked || !dirty} onClick={save}>Save limits</button>
        <button className="cta sm" disabled={!dirty} onClick={() => setEdits({})}>Discard</button>
        {msg && <span className="hint">{msg}</span>}
      </div>
    </div>
  );
}
