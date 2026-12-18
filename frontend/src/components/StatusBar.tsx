import { useState } from "react";
import { fmtSecs, tri } from "../lib/format.ts";
import { ChangelogModal } from "./ChangelogModal.tsx";
import { versionLabel } from "../lib/version_label.ts";
import { VersionSkewPopover } from "./VersionSkewPopover.tsx";
import { useRelay } from "./useRelay.ts";
import { labPc, localOperator } from "../lib/update.ts";

const SITE_VERSION = typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "0.0.0";
const BUILD_ID = typeof __BUILD_ID__ === "string" ? __BUILD_ID__ : "";

export interface StatusBarProps {
  state: string; backend: string; pollHz: number | null; reachable: boolean;
  estop: boolean | null; drivesReady: boolean | null; heaterOn: boolean | null; heaterOnS: number; heaterMaxS: number;
  recActive: boolean; recRun: string | null; printState: string; version: string | null; build?: string | null; platform?: string | null;
  /** Ink delivery system segment (lib/ids_link.ts idsSegment). */
  ids?: { label: string; value: string; level: "none" | "warnv" | "bad" };
}

/** Bottom status bar (family rule): never shows green; faults red, unknowns amber. */
export function StatusBar(p: StatusBarProps) {
  const [showLog, setShowLog] = useState(false);
  const [showSkew, setShowSkew] = useState(false);
  const relay = useRelay();
  // "op" is the operator on THIS computer: through a relay p.version/build/platform are the lab PC's.
  const fwd = { version: p.version ?? null, build: p.build ?? null, platform: p.platform ?? null };
  const op = localOperator(fwd, relay);
  const lab = labPc(fwd, relay);
  const unknown = p.estop === null || p.drivesReady === null;
  return (
    <footer className="statusbar">
      <span className={!p.reachable ? "bad" : ""}>operator <b>{p.reachable ? "ok" : "UNREACHABLE"}</b></span>
      <span className={p.state === "fault" ? "bad" : ""}>controller <b>{p.state}</b></span>
      <span className={p.estop ? "bad" : p.estop === null ? "warnv" : ""}>e-stop <b>{tri(p.estop, "ASSERTED", "clear")}</b></span>
      <span className={p.drivesReady === false ? "bad" : p.drivesReady === null ? "warnv" : ""}>drives <b>{tri(p.drivesReady, "ready", "NOT READY")}</b></span>
      <span className={p.heaterOn ? "bad" : p.heaterOn === null ? "warnv" : ""}>heater <b>{tri(p.heaterOn, `ON ${fmtSecs(p.heaterOnS)}`, "off")}</b>{p.heaterOn ? <span className="muted"> / {fmtSecs(p.heaterMaxS)}</span> : null}</span>
      {p.ids && <span className={p.ids.level === "none" ? "" : p.ids.level} title="ink delivery system, from the IDS tab">{p.ids.label} <b>{p.ids.value}</b></span>}
      {unknown && p.state !== "disconnected" && <span className="warnv">STATUS UNKNOWN</span>}
      <span className="right">
        {p.printState !== "idle" && <span className={p.printState === "fault" ? "bad" : ""}>print <b>{p.printState}</b></span>}
        {p.recActive && <span title="telemetry, layer times and events are being written to this run folder">logging <b>{p.recRun}</b></span>}
        {(() => {
          const v = versionLabel({ siteVersion: SITE_VERSION, siteBuild: BUILD_ID, opVersion: op.version, opBuild: op.build });
          const tip = v.buildsDiffer
            ? "The console and the operator are built from different commits — click for what to do (and the update command)."
            : "console + operator versions — click for the changelog";
          return (
            <button className="ver-badge" title={tip} onClick={() => (v.buildsDiffer ? setShowSkew(true) : setShowLog(true))}
              style={{ background: "none", border: "none", padding: 0, cursor: "pointer", color: "inherit", font: "inherit" }}>
              <span className={v.buildsDiffer ? "warnv" : "muted"}>{v.text}{v.buildsDiffer ? " ≠" : ""}</span>
            </button>
          );
        })()}
      </span>
      {showSkew && (
        <VersionSkewPopover siteVersion={SITE_VERSION} siteBuild={BUILD_ID} opVersion={op.version} opBuild={op.build}
          platform={op.platform} lab={lab} onChangelog={() => { setShowSkew(false); setShowLog(true); }} onClose={() => setShowSkew(false)} />
      )}
      {showLog && <ChangelogModal siteVersion={SITE_VERSION} buildId={BUILD_ID} operatorVersion={op.version} onClose={() => setShowLog(false)} />}
    </footer>
  );
}
