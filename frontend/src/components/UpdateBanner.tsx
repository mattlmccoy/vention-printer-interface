import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { detectOs, inPlaceUpdateCommand, labPc, localOperator, newestVersion, operatorBehind, osFromPlatform } from "../lib/update.ts";
import { useLatestRelease } from "./useLatestRelease.ts";
import { useRelay } from "./useRelay.ts";

const SITE_VERSION = __APP_VERSION__;  // baked from the backend __version__ at build time
const POLL_MS = 30_000;

/** A top banner shown only when the local operator is OLDER than the version this site was built
 *  from — i.e. the user is on the auto-deployed GitHub Pages site but hasn't updated their local
 *  operator. It shows the one install command (which updates + restarts the operator) for their OS.
 *  Dismissal is remembered per site version, so a newer release re-surfaces it. */
export function UpdateBanner() {
  const [opVersion, setOpVersion] = useState<string | null>(null);
  const [opPlatform, setOpPlatform] = useState<string | null>(null);
  const relay = useRelay(POLL_MS);
  // Compare with GitHub's latest too: a page the operator serves itself is never behind itself.
  const target = newestVersion(SITE_VERSION, useLatestRelease());
  const [dismissed, setDismissed] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const tick = () => {
      api.health()
      .then((h) => { if (alive) { setOpVersion(h.version ?? null); setOpPlatform(h.platform ?? null); } })
      .catch(() => {});
    };
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => { alive = false; clearInterval(id); };
  }, []);

  const key = `vpi.updateDismissed.${target}`;
  useEffect(() => {
    try { setDismissed(localStorage.getItem(key) === "1"); } catch { /* private mode */ }
  }, [key]);

  // The operator on THIS computer (the relay itself when relaying); the lab PC is only an indicator.
  const fwd = { version: opVersion, build: null, platform: opPlatform };
  const op = localOperator(fwd, relay);
  const lab = labPc(fwd, relay);
  const opBehind = operatorBehind(op.version, target);
  const labBehind = !!lab && operatorBehind(lab.version, target);
  if (dismissed || (!opBehind && !labBehind)) return null;
  // In-place update for an installed operator, for its own OS. (The install one-liner would
  // regenerate the macOS LaunchAgent plist and drop flags added to it.)
  const { label, command } = inPlaceUpdateCommand(osFromPlatform(op.platform) ?? detectOs(navigator.userAgent));
  const dismiss = () => { setDismissed(true); try { localStorage.setItem(key, "1"); } catch { /* */ } };
  const copy = () => {
    navigator.clipboard?.writeText(command).then(() => { setCopied(command); setTimeout(() => setCopied(null), 1500); }).catch(() => {});
  };

  return (
    <div className="update-banner" role="status">
      {opBehind && (
        <div className="update-row">
          <span className="msg">
            Update available — <b>v{target}</b>. Your operator is running <b>v{op.version}</b>.
            Run this on {lab ? "this computer" : "the operator machine"} ({label}), then reconnect (it restarts itself):
          </span>
          <code className="cmd">{command}</code>
          <button className="small" onClick={copy}>{copied === command ? "copied" : "copy"}</button>
          <button className="x" aria-label="dismiss" title="dismiss until the next release" onClick={dismiss}>×</button>
        </div>
      )}
      {labBehind && (
        <div className="update-row">
          <span className="msg">
            The lab PC (server) is on <b>v{lab?.version}</b> and needs updating to v{target} — update it on the PC
            (the command is in Settings → Update).
          </span>
          {!opBehind && <button className="x" aria-label="dismiss" title="dismiss until the next release" onClick={dismiss}>×</button>}
        </div>
      )}
    </div>
  );
}
