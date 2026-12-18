import { useEffect, useState, type ReactNode } from "react";
import { api, type MeteorTelemetry } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import { loadQuickDefaults, quickActionState, quickButtonDisabled, quickExtras } from "../lib/quick_actions.ts";
import { maintenanceView } from "../lib/maintenance.ts";
import type { StatusPayload } from "../lib/telemetry.ts";
import type { Call } from "./views/types.ts";

const store = typeof localStorage === "undefined" ? null : localStorage;
const PRINTHEAD = 3;
const RECOATER = 4;

/** The same small strip on Print, Priming, Control and Meteor: Spit, Clean, Park at spittoon,
 *  Home printhead, Home recoater, Stop motion, plus Heater off / Cancel clean / Clear fault only
 *  when they apply. Spit and clean park first and are interlocked by the operator (they only fire
 *  over the spittoon); counts come from the Meteor › Nozzles card's last-used values. In Edit page
 *  each button gets a "show" tickbox; hidden ones don't render outside edit mode. */
export function QuickActions({ gates, call, status = null, editing = false, hidden, onToggle }: {
  gates: Gates; call: Call; status?: StatusPayload | null;
  editing?: boolean; hidden?: ReadonlySet<string>; onToggle?: (id: string) => void;
}) {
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
  const mv = status?.print ? maintenanceView(status.print) : null;
  const parked = status?.print?.maintenance?.active === true;
  const why = quickActionState({ controllable: gates.controllable, printActive: gates.printActive, meteorReachable: tel?.reachable === true, spittoonMm: spittoon, maintenance: parked });
  const x = quickExtras({
    connected: gates.connected, controllable: gates.controllable, printActive: gates.printActive,
    heaterOn: status?.controller.heater.on ?? null, cleanRunning: tel?.clean?.state === "running",
    faulted: status?.controller.state === "fault", maintenance: parked,
  });
  const control = gates.controllable ? null : "take control (ARM) first";
  const btn = (id: string, label: ReactNode, reason: string | null, act: () => void, cls = "small") => {
    if (!editing && hidden?.has(id)) return null;
    const off = hidden?.has(id) ?? false;
    return (
      <span key={id} className={`qa-item${editing && off ? " qa-off" : ""}`}>
        {editing && <label className="qa-show"><input type="checkbox" checked={!off} onChange={() => onToggle?.(id)} />show</label>}
        <button className={cls} disabled={quickButtonDisabled(id, editing, reason)} title={reason ?? undefined} onClick={act}>{label}</button>
      </span>
    );
  };
  const stop = () => {
    if (x.stopConfirm && !window.confirm(x.stopConfirm)) return;
    void call("stop motion", () => api.stop());
  };
  return (
    <div className="quick-actions" data-testid="quick-actions">
      <span className="k">Quick</span>
      {btn("spit", `Spit ×${d.spitCount}`, why.spit, () => call("quick spit", () => api.meteorSpit({ count: d.spitCount, park: true })))}
      {btn("clean", `Clean ${d.cleanS} s`, why.clean, () => call("quick clean", () => api.meteorClean({ duration_s: d.cleanS, freq_hz: d.cleanHz, park: true })))}
      {btn("unblock", "Unblock", why.spit, () => {
        if (!window.confirm("Unblock: ink supply on and flowing? The printhead parks over the spittoon and fires 5 bursts on the binary waveform at each head's voltage limit. Stops at 45 °C; everything goes back after.")) return;
        void call("unblock", () => api.meteorUnblock());
      }, "small warn")}
      {btn("park", "Park at spittoon", why.park, () => call("park at spittoon", () => api.move(PRINTHEAD, "abs", spittoon as number)))}
      {btn("homePrinthead", "Home printhead", why.home, () => call("home printhead", () => api.home([PRINTHEAD])))}
      {btn("homeRecoater", "Home recoater", x.homeRecoater, () => call("home recoater", () => api.home([RECOATER])))}
      {mv?.button && !gates.printActive && btn("maintenance", "Nozzle maintenance", control,
        () => call("nozzle maintenance", api.printMaintenance), "small warn")}
      {mv?.done && btn("maintenanceDone", "DONE: head back", control,
        () => call("end nozzle maintenance", api.printMaintenanceEnd), "small primary")}
      {btn("stop", "Stop motion", x.stop, stop, "small danger")}
      {x.cancelClean && btn("cancelClean", "Cancel clean", null, () => call("cancel clean", () => api.meteorCleanCancel()), "small warn")}
      {x.heaterOff && btn("heaterOff", "Heater off", null, () => call("heater off", () => api.heaterOff()), "small warn")}
      {x.clearFault && btn("clearFault", "Clear fault", null, () => call("clear fault", () => api.clearFault()), "small warn")}
      <span className="from">{parked ? "nozzle maintenance: the axes are locked until DONE (Stop motion still works)" : gates.printActive ? "locked during a print (Stop motion still works)" : "counts from Meteor › Nozzles (last used)"}</span>
    </div>
  );
}
