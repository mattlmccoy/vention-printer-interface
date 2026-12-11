import { useEffect, useState } from "react";
import { api, type MeteorAutoSpit } from "../../lib/api.ts";
import { Toggle } from "../Toggle.tsx";

/** Idle auto-spit: while the printhead sits parked over the spittoon and no print runs, the
 *  operator spits `count` per nozzle every `interval_s`. It never moves the head; `waiting` is the
 *  operator's own reason it isn't spitting right now (not over the spittoon, a print running…). */
export function AutoSpitRow() {
  const [st, setSt] = useState<MeteorAutoSpit | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [interval, setIntervalS] = useState("30");
  const [count, setCount] = useState("200");

  useEffect(() => {
    let live = true;
    const load = () => api.meteorAutoSpit()
      .then((x) => { if (!live) return; setSt(x); setErr(null); })
      .catch((e: unknown) => { if (live) setErr(e instanceof Error ? e.message : String(e)); });
    load();
    const id = setInterval(load, 5000);
    return () => { live = false; clearInterval(id); };
  }, []);
  useEffect(() => { if (st) { setIntervalS(String(st.interval_s)); setCount(String(st.count)); } }, [st?.interval_s, st?.count]);

  const save = (enabled: boolean) => api.setMeteorAutoSpit({ enabled, interval_s: Number(interval), count: Number(count) })
    .then((x) => { setSt(x); setErr(null); })
    .catch((e: unknown) => setErr(e instanceof Error ? e.message : String(e)));

  return (
    <div className="mtr-autospit">
      <div className="row">
        <Toggle label="Auto-spit while parked" checked={st?.enabled === true} disabled={!st} onChange={(v) => save(v)} />
        <span className="hint">every</span>
        <input type="number" min={5} max={3600} value={interval} disabled={!st} onChange={(e) => setIntervalS(e.target.value)}
          onBlur={() => { if (st?.enabled) save(true); }} style={{ width: 64 }} aria-label="auto-spit interval (s)" />
        <span className="hint">s ·</span>
        <input type="number" min={1} max={65535} value={count} disabled={!st} onChange={(e) => setCount(e.target.value)}
          onBlur={() => { if (st?.enabled) save(true); }} style={{ width: 72 }} aria-label="auto-spit count" />
        <span className="hint">per nozzle</span>
      </div>
      <div className="hint" data-testid="auto-spit-status">
        {err ? err : !st ? "…" : st.enabled ? st.waiting : "Off. When on, it spits only while the printhead is stopped over the spittoon and no print runs — it never moves the head."}
      </div>
    </div>
  );
}
