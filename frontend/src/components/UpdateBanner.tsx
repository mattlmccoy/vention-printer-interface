import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { detectOs, updateTargets, type RelayInfo } from "../lib/update.ts";

const SITE_VERSION = __APP_VERSION__;  // baked from the backend __version__ at build time
const POLL_MS = 30_000;

/** A top banner shown only when the local operator is OLDER than the version this site was built
 *  from — i.e. the user is on the auto-deployed GitHub Pages site but hasn't updated their local
 *  operator. It shows the one install command (which updates + restarts the operator) for their OS.
 *  Dismissal is remembered per site version, so a newer release re-surfaces it. */
export function UpdateBanner() {
  const [opVersion, setOpVersion] = useState<string | null>(null);
  const [opPlatform, setOpPlatform] = useState<string | null>(null);
  const [relay, setRelay] = useState<RelayInfo | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const tick = () => {
      api.health()
      .then((h) => { if (alive) { setOpVersion(h.version ?? null); setOpPlatform(h.platform ?? null); } })
      .catch(() => {});
      // A relay forwards /api/health to the lab PC; /relay/status is the relay itself (404 otherwise).
      api.relayStatus().then((r) => { if (alive) setRelay(r?.relay ? r : null); }).catch(() => { if (alive) setRelay(null); });
    };
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => { alive = false; clearInterval(id); };
  }, []);

  const key = `vpi.updateDismissed.${SITE_VERSION}`;
  useEffect(() => {
    try { setDismissed(localStorage.getItem(key) === "1"); } catch { /* private mode */ }
  }, [key]);

  const targets = updateTargets({
    siteVersion: SITE_VERSION,
    health: { version: opVersion, platform: opPlatform },
    relay,
    fallbackOs: detectOs(navigator.userAgent),
  });
  if (dismissed || targets.length === 0) return null;
  // In-place update for an installed operator, for EACH machine's own OS. (The install one-liner
  // would regenerate the macOS LaunchAgent plist and drop flags added to it.)
  const dismiss = () => { setDismissed(true); try { localStorage.setItem(key, "1"); } catch { /* */ } };
  const copy = (command: string) => {
    navigator.clipboard?.writeText(command).then(() => { setCopied(command); setTimeout(() => setCopied(null), 1500); }).catch(() => {});
  };

  return (
    <div className="update-banner" role="status">
      {targets.map((t, i) => (
        <div key={t.where} className="update-row">
          <span className="msg">
            {i === 0 && <>Update available — <b>v{SITE_VERSION}</b>. </>}
            {relay ? <>{t.where === "the lab PC" ? "The lab PC" : "This computer (the relay)"} is running <b>v{t.version}</b>. Run this on {t.where} ({t.label}):</>
              : <>Your operator is running <b>v{t.version}</b>. Run this on the operator machine ({t.label}), then reconnect (it restarts itself):</>}
          </span>
          <code className="cmd">{t.command}</code>
          <button className="small" onClick={() => copy(t.command)}>{copied === t.command ? "copied" : "copy"}</button>
          {i === 0 && <button className="x" aria-label="dismiss" title="dismiss until the next release" onClick={dismiss}>×</button>}
        </div>
      ))}
    </div>
  );
}
