import { useEffect, useState } from "react";
import { api, type MeteorTelemetry } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import { loadQuickDefaults, quickActionState } from "../lib/quick_actions.ts";
import type { Call } from "./views/types.ts";

const store = typeof localStorage === "undefined" ? null : localStorage;
const PRINTHEAD = 3;

/** The same small strip on Print, Priming, Control and Meteor: Spit, Clean, Park at spittoon,
 *  Home printhead. Spit and clean park first and are interlocked by the operator (they only fire
 *  over the spittoon); counts come from the Meteor › Nozzles card's last-used values. */
export function QuickActions({ gates, call }: { gates: Gates; call: Call }) {
  const [tel, setTel] = useState<MeteorTelemetry | null>(null);
  const [d, setD] = useState(() => loadQuickDefaults(store));
  useEffect(() => {
    let live = true;
    const load = () => {
      api.meteorTelemetry().then((t) => { if (live) setTel(t); }).catch(() => { if (live) setTel(null); });
      setD(loadQuickDefaults(store));
    };
    load();
    const id = setInterval(load, 5000);
    return () => { live = false; clearInterval(id); };
  }, []);
  const spittoon = typeof tel?.spittoon_mm === "number" ? tel.spittoon_mm : null;
  const why = quickActionState({ controllable: gates.controllable, printActive: gates.printActive, meteorReachable: tel?.reachable === true, spittoonMm: spittoon });
  const btn = (label: string, reason: string | null, act: () => void) => (
    <button className="small" disabled={reason != null} title={reason ?? undefined} onClick={act}>{label}</button>
  );
  return (
    <div className="quick-actions" data-testid="quick-actions">
      <span className="k">Quick</span>
      {btn(`Spit ×${d.spitCount}`, why.spit, () => call("quick spit", () => api.meteorSpit({ count: d.spitCount, park: true })))}
      {btn(`Clean ${d.cleanS} s`, why.clean, () => call("quick clean", () => api.meteorClean({ duration_s: d.cleanS, freq_hz: d.cleanHz, park: true })))}
      {btn("Park at spittoon", why.park, () => call("park at spittoon", () => api.move(PRINTHEAD, "abs", spittoon as number)))}
      {btn("Home printhead", why.home, () => call("home printhead", () => api.home([PRINTHEAD])))}
      <span className="from">{gates.printActive ? "locked during a print" : "counts from Meteor › Nozzles (last used)"}</span>
    </div>
  );
}
