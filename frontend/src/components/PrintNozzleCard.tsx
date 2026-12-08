import { useEffect, useState } from "react";
import { api, type MeteorTelemetry } from "../lib/api.ts";
import type { StatusPayload } from "../lib/telemetry.ts";
import { NozzleControls } from "./meteor/NozzleControls.tsx";

const ALL_HEADS = [{ pcc: 0, hdc: 0, label: "All heads" }];

/** Compact printhead card on the Print tab: head temperature + the interlocked Spit control, so
 *  nozzles can be cleared right before START or during a run (queued to the next spittoon stop).
 *  Hidden when the operator has no Meteor Remote API connection. */
export function PrintNozzleCard({ status, onOpenMeteor }: { status: StatusPayload | null; onOpenMeteor?: () => void }) {
  const [tel, setTel] = useState<MeteorTelemetry | null>(null);
  const load = () => api.meteorTelemetry().then(setTel).catch(() => setTel(null));
  useEffect(() => {
    load();
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, []);
  if (!tel?.enabled) return null;
  const temp = typeof tel.head_temp_c === "number" ? `${tel.head_temp_c.toFixed(1)} °C` : "—";
  return (
    <div className="mtr-card">
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
        <span style={{ font: "600 12px var(--font-mono)", letterSpacing: ".09em", textTransform: "uppercase", color: "var(--label)" }}>Printhead nozzles</span>
        <span className="mtr-note">head {temp}{onOpenMeteor && <> · <button className="mtr-btn ghost" style={{ height: 24, padding: "0 4px" }} onClick={onOpenMeteor}>Meteor control →</button></>}</span>
      </div>
      <NozzleControls status={status} tel={tel} targets={ALL_HEADS} compact onChanged={load} />
    </div>
  );
}
