import { useEffect, useState } from "react";
import { api, type Health } from "../lib/api.ts";
import {
  cliInstallCommand, detectOs, inPlaceUpdateCommand, labPc, localOperator, mismatchAdvice, newestVersion, operatorBehind, osFromPlatform,
  updateCommand, type Os,
} from "../lib/update.ts";
import { useLatestRelease } from "./useLatestRelease.ts";
import { useRelay } from "./useRelay.ts";

const SITE_VERSION = __APP_VERSION__;
const SITE_BUILD = __BUILD_ID__;
const OSES: ReadonlyArray<[Os, string]> = [["mac", "macOS"], ["windows", "Windows"], ["linux", "Linux"]];

export function CopyCmd({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard?.writeText(command)
      .then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })
      .catch(() => {});
  };
  return (
    <div className="cmdrow">
      <code>{command}</code>
      <button className="small" onClick={copy}>{copied ? "copied" : "copy"}</button>
    </div>
  );
}

/** Settings → Update & install: the same update command the out-of-date banner and the version
 *  popover show, available any time, plus the full reinstall and the commands-only install. */
export function UpdatePanel() {
  const [health, setHealth] = useState<Health | null>(null);
  const [err, setErr] = useState(false);
  const [os, setOs] = useState<Os | null>(null);
  // "operator" = the one on THIS computer (the relay itself when relaying: /api/health is then the
  // lab PC's, shown only as a "needs updating" indicator).
  const relay = useRelay();
  const fwd = { version: health?.version ?? null, build: health?.build ?? null, platform: health?.platform ?? null };
  const op = localOperator(fwd, relay);
  const lab = labPc(fwd, relay);
  const opOs = osFromPlatform(op.platform);
  const labOs = osFromPlatform(lab?.platform ?? null);
  const latest = useLatestRelease();
  const target = newestVersion(SITE_VERSION, latest);  // a self-served page is never behind itself
  const labBehind = !!lab && operatorBehind(lab.version, target);
  const ghAhead = target !== SITE_VERSION && operatorBehind(op.version, target);

  useEffect(() => {
    api.health().then((h) => { setHealth(h); setErr(false); }).catch(() => setErr(true));
  }, []);

  const shown: Os = os ?? opOs ?? detectOs(typeof navigator === "undefined" ? "" : navigator.userAgent);
  const opVersion = op.version;
  const same = !ghAhead && opVersion === SITE_VERSION && (!op.build || !SITE_BUILD || op.build === SITE_BUILD);
  const advice = opVersion ? mismatchAdvice({ siteVersion: SITE_VERSION, opVersion }) : null;
  const inPlace = inPlaceUpdateCommand(shown);
  // On the relay computer itself, a full reinstall must keep --relay (it regenerates the service).
  const full = updateCommand(shown, relay && shown === opOs ? relay.link_file : null);
  const forLab = !!lab && shown === labOs && shown !== opOs;
  const cli = cliInstallCommand(shown);

  return (
    <div className="body upd">
      <div className="kv">
        <span>console</span><span className="v">v{SITE_VERSION}{SITE_BUILD ? ` · ${SITE_BUILD}` : ""}</span>
        <span>latest on GitHub</span><span className="v">{latest ? `v${latest}` : "unknown (GitHub not reachable)"}</span>
        <span>operator</span>
        <span className="v">
          {health || relay ? (op.version ? `v${op.version}${op.build ? ` · ${op.build}` : ""}` : "unknown") : err ? "not reachable" : "…"}
          {opOs && <span className="hint" style={{ marginLeft: 8 }}>{OSES.find(([o]) => o === opOs)?.[1]}{relay ? " · relay to the lab PC" : ""}</span>}
        </span>
        {lab && <>
          <span>lab PC</span>
          <span className="v">
            v{lab.version ?? "?"}{lab.build ? ` · ${lab.build}` : ""}
            <span className={labBehind ? "warnv" : "hint"} style={{ marginLeft: 8 }}>{labBehind ? "needs updating (run the Windows command on the PC)" : "up to date"}</span>
          </span>
        </>}
      </div>
      <div className={`upd-state ${!health ? "" : same && !labBehind ? "ok" : "warn"}`}>
        {!health ? (err ? "The operator isn't answering, so its version is unknown." : "Checking the operator…")
          : ghAhead ? `GitHub has v${target}; this operator runs v${opVersion}. Update it with the command below (this page updates with it).`
          : same ? `Up to date: the operator matches this console.${labBehind ? " The lab PC still needs updating." : ""}`
          : advice?.text ?? "This computer's relay is too old to report its version: update it with the command below."}
      </div>

      <div className="upd-os">
        <span className="hint" style={{ marginTop: 0 }}>Commands for</span>
        <span className="seg" style={{ margin: 0 }}>
          {OSES.map(([o, label]) => (
            <button key={o} type="button" className={`small${shown === o ? " on" : ""}`} aria-pressed={shown === o} onClick={() => setOs(o)}>
              {label}{o === opOs ? " (operator)" : o === labOs ? " (lab PC)" : ""}
            </button>
          ))}
        </span>
      </div>

      <section>
        <div className="upd-h">Update the operator</div>
        <p className="hint">The command the update banner shows. Run it on {forLab ? "the lab PC" : "the operator machine"}: it switches the
          checkout to <code>main</code>, pulls, updates the Python environment and the <code>vpi-*</code> commands,
          and restarts the background service{shown === "windows" ? " (it refuses while a print, macro, homing, recording or the heater is active)" : ""}.
          Reconnect afterwards. It stops if the checkout has uncommitted changes.</p>
        <CopyCmd command={inPlace.command} />
      </section>

      <section>
        <div className="upd-h">Full install or repair</div>
        <p className="hint">First-time setup, or when the update above fails. Installs the tools, clones or
          updates the checkout, builds the console, puts the <code>vpi-*</code> commands on the PATH and
          re-creates the background service.{shown === "mac" ? " On macOS this rewrites the service's settings, so flags added to it by hand are dropped." : ""}</p>
        <CopyCmd command={full.command} />
      </section>

      <section>
        <div className="upd-h">Just the vpi-* commands</div>
        <p className="hint">Puts <code>vpi-serve</code>, <code>vpi-probe</code> and <code>vpi-monitor</code> on the
          PATH without touching the service. Open a new terminal afterwards; then they run from any folder.</p>
        <CopyCmd command={cli.command} />
      </section>

      <p className="hint">All three assume the default checkout at <code>~/vention-printer-interface</code>.</p>
    </div>
  );
}
