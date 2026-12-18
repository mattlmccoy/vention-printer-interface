import { useEffect, useState } from "react";
import { idsSegment, idsStale, type IdsAck, type IdsCommand } from "../lib/ids_link.ts";
import { NumberField } from "./NumberField.tsx";
import type { IdsLink } from "./useIdsLink.ts";

const f1 = (n: number | null | undefined) => (typeof n === "number" ? n.toFixed(1) : "—");
const onOff = (b: 0 | 1 | null | undefined) => (b === 1 ? "on" : b === 0 ? "off" : "—");
const upDown = (b: 0 | 1 | null | undefined) => (b === 1 ? "up" : b === 0 ? "down" : "—");

/** Ink delivery system (IDS) in the right dock: live readings, and controls while the IDS screen
 *  allows printer-console control. The IDS tab executes every command through its own interlocks
 *  and answers accepted/rejected; we only ask. */
export function IdsPanel({ ids }: { ids: IdsLink }) {
  const s = ids.status;
  const seg = idsSegment(s, ids.now);
  const live = !idsStale(s, ids.now) && (s?.connection === "CONNECTED" || s?.connection === "SIMULATION");
  const canControl = live && !!s?.controlAllowed;
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<(IdsAck & { label: string }) | null>(null);
  const [vac, setVac] = useState(28);
  const [flow, setFlow] = useState(50);
  const [target, setTarget] = useState(25);
  const [maxHeater, setMaxHeater] = useState(35);
  // Seed the fields from the IDS the first time it is live.
  const [seeded, setSeeded] = useState(false);
  useEffect(() => {
    if (!live || seeded || !s) return;
    if (typeof s.vacuumSetpoint === "number") setVac(s.vacuumSetpoint);
    if (typeof s.flowSetpoint === "number") setFlow(s.flowSetpoint);
    const t = s.tempControl?.enabled ? s.tempControl.targetC : s.fluidTargetC;
    if (typeof t === "number") setTarget(t);
    const m = s.tempControl?.enabled ? s.tempControl.maxC : s.maxHeaterC;
    if (typeof m === "number") setMaxHeater(m);
    setSeeded(true);
  }, [live, seeded, s]);

  const run = async (label: string, command: IdsCommand, value?: unknown, confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(true);
    const ack = await ids.send(command, value);
    setBusy(false);
    setResult({ ...ack, label });
  };
  const dis = !canControl || busy;
  const tc = s?.tempControl;

  return (
    <>
      <div className="dock-head">
        <span className="dock-title">ink delivery (IDS)</span>
        <span className={`ids-state ${seg.level}`}>{!live ? seg.value : s?.simulation ? "simulation" : s?.run === 1 ? "running" : "stopped"}</span>
      </div>
      <div className="dock-body">
        <div className="dock-mini">
          <div className="dm"><span className="k">fluid</span><span className="v">{f1(s?.fluidC)}°C</span></div>
          <div className="dm"><span className="k">aux heater</span><span className="v">{f1(s?.auxC)}°C</span></div>
          <div className="dm"><span className="k">vacuum</span><span className="v">{f1(s?.vacuum)}<small> sp {s?.vacuumSetpoint ?? "—"}</small></span></div>
        </div>
        <div className="dock-mini">
          <div className="dm"><span className="k">weir</span><span className="v">{upDown(s?.weir)}</span></div>
          <div className={`dm${s?.weirOvf === 1 ? " bad" : ""}`} title="weir overflow float: down is normal; up means overflow and R17 cuts vacuum"><span className="k">weir ovf</span><span className="v">{upDown(s?.weirOvf)}</span></div>
          <div className="dm"><span className="k">input pump</span><span className="v">{onOff(s?.inputPump)}</span></div>
        </div>
        {live && (s?.purge === 1 || s?.flush === 1 || s?.drain === 1 || tc?.enabled) && (
          <div className="row ids-modes">
            {s?.purge === 1 && <span className="pill warn">purge on</span>}
            {s?.flush === 1 && <span className="pill warn">flush on</span>}
            {s?.drain === 1 && <span className="pill warn">drain on</span>}
            {tc?.enabled && <span className="pill">smooth temp {tc.targetC}°C / max {tc.maxC}°C</span>}
          </div>
        )}
        {!live && (
          <div className="muted ids-note">No data from the IDS GUI. Open it on the lab PC and connect (or start its simulator); it sends here every second.</div>
        )}
        {live && !s?.controlAllowed && (
          <div className="muted ids-note">Control is off. On the IDS screen, switch on <b>Allow printer console control</b>.</div>
        )}

        <div className="dock-actions">
          <button className="cta primary" disabled={dis || s?.run === 1} onClick={() => run("Run", "run", undefined, "Start IDS Run (vacuum, recirculation and heating)?")}>RUN</button>
          <button className="cta" disabled={dis || s?.run === 0} onClick={() => run("Stop", "stop", undefined, "Stop IDS Run? Purge/Flush/Drain are unchanged.")}>STOP</button>
          <button className="cta" disabled={dis} onClick={() => run("Stop & Drain", "stop_drain", undefined, "Stop IDS Run, wait for the wind-down (about 15 s), then start Drain? Check the waste route first.")}>STOP & DRAIN</button>
          <button className="cta danger" disabled={dis} onClick={() => run("All Modes Off", "all_modes_off", undefined, "Send OFF for Run, Purge, Flush and Drain on the IDS?")}>ALL OFF</button>
        </div>

        <div className="ids-sp">
          <label>vacuum sp %<NumberField value={vac} onChange={setVac} min={0} max={100} disabled={dis} /></label>
          <button className="cta sm" disabled={dis} onClick={() => run("Vacuum setpoint", "set_vacuum", vac)}>set</button>
          <label>recirc drive %<NumberField value={flow} onChange={setFlow} min={0} max={100} disabled={dis} /></label>
          <button className="cta sm" disabled={dis} onClick={() => run("Recirc drive", "set_flow", flow)}>set</button>
          <label>fluid target °C<NumberField value={target} onChange={setTarget} min={0} max={70} disabled={dis} /></label>
          <button className="cta sm" disabled={dis} onClick={() => run("Fluid target", tc?.enabled ? "temp_control" : "set_temperature", tc?.enabled ? { enabled: true, targetC: target, maxC: maxHeater } : target)}>set</button>
          <label>max heater °C<NumberField value={maxHeater} onChange={setMaxHeater} min={20} max={100} disabled={dis} /></label>
          <button className="cta sm" disabled={dis} onClick={() => run("Max heater", tc?.enabled ? "temp_control" : "set_max_heater", tc?.enabled ? { enabled: true, targetC: target, maxC: maxHeater } : maxHeater)}>set</button>
        </div>

        <button className={`cta${tc?.enabled ? "" : " primary"}`} disabled={dis}
          onClick={() => tc?.enabled
            ? run("Smooth temperature control", "temp_control", { enabled: false })
            : run("Smooth temperature control", "temp_control", { enabled: true, targetC: target, maxC: maxHeater },
              `Turn on IDS smooth temperature control: fluid ${target} °C, aux heater never above ${maxHeater} °C?`)}>
          {tc?.enabled ? "SMOOTH TEMP CONTROL: TURN OFF" : "SMOOTH TEMP CONTROL: TURN ON"}
        </button>

        {result && <div className={`ids-result ${result.ok ? "" : "bad"}`}>{result.label}: {result.ok ? "accepted" : "rejected"} — {result.message}</div>}
      </div>
    </>
  );
}
