/** Operator update detection: is the local operator behind the version this site was built from,
 *  and what command re-installs (which updates + restarts) it on each OS. */

export type Os = "mac" | "windows" | "linux" | "other";

const REPO = "https://raw.githubusercontent.com/mattlmccoy/vention-printer-interface/main";

/** Parse "0.2.0" → [0,2,0]; null when it isn't a dotted numeric version (e.g. "dev", ""). */
function parse(v: string | null | undefined): number[] | null {
  if (!v) return null;
  const parts = v.trim().split(".");
  if (parts.length === 0) return null;
  const nums = parts.map((p) => Number(p));
  return nums.every((n) => Number.isInteger(n) && n >= 0) ? nums : null;
}

function cmp(a: number[], b: number[]): number {
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d !== 0) return d < 0 ? -1 : 1;
  }
  return 0;
}

/** True only when both versions parse and the operator's is strictly older than the site's.
 *  Unknown/unparseable/operator-ahead all return false — never nag on uncertainty. */
export function operatorBehind(operatorVersion: string | null | undefined, siteVersion: string): boolean {
  const op = parse(operatorVersion);
  const site = parse(siteVersion);
  if (op === null || site === null) return false;
  return cmp(op, site) < 0;
}

/** Where the latest released version is published: the backend __init__.py on main (raw.githubusercontent
 *  sends Access-Control-Allow-Origin: * and caches 5 min). */
export const LATEST_VERSION_URL = `${REPO}/backend/vention_printer_interface/__init__.py`;

/** `__version__ = "x.y.z"` from that file's text; null when absent or not a dotted version. */
export function versionFromInitPy(text: string): string | null {
  const m = /^__version__\s*=\s*["']([^"']+)["']/m.exec(text);
  return m && parse(m[1]) ? m[1] : null;
}

/** The version to compare against: this console's baked version or GitHub's latest, whichever is
 *  newer. A page an operator serves itself (e.g. the lab PC's own) is never behind itself, so
 *  without GitHub it would always read "up to date". Unknown GitHub → the console's version. */
export function newestVersion(consoleVersion: string, latest: string | null | undefined): string {
  return latest && operatorBehind(consoleVersion, latest) ? latest : consoleVersion;
}

export function detectOs(userAgent: string): Os {
  const ua = userAgent.toLowerCase();
  if (ua.includes("mac")) return "mac";
  if (ua.includes("win")) return "windows";
  if (ua.includes("linux") || ua.includes("x11")) return "linux";
  return "other";
}

/** The install one-liner for an OS — re-running it updates the checkout, rebuilds, and restarts the
 *  always-on operator service (idempotent; see install.sh / install.ps1). */
export function updateCommand(os: Os, relayLink?: string | null): { label: string; command: string } {
  if (os === "windows") {
    return { label: "Windows (PowerShell)", command: `irm ${REPO}/install.ps1 | iex` };
  }
  const label = os === "mac" ? "macOS" : os === "linux" ? "Linux" : "macOS / Linux";
  // The installer regenerates the service; without VPI_RELAY_LINK a relay computer loses --relay.
  const env = relayLink ? `VPI_RELAY_LINK="${relayLink}" ` : "";
  return { label, command: `curl -fsSL ${REPO}/install.sh | ${env}bash` };
}

/** The OPERATOR's OS, from /api/health `platform` (Python platform.platform(), e.g.
 *  "macOS-27.0-arm64-arm-64bit-Mach-O"). Preferred over the browser's user agent: the console may
 *  be open on a different machine than the operator. Null when unrecognised. */
export function osFromPlatform(platform: string | null): Os | null {
  const p = (platform ?? "").toLowerCase();
  if (p.startsWith("macos") || p.startsWith("darwin")) return "mac";
  if (p.startsWith("windows")) return "windows";
  if (p.startsWith("linux")) return "linux";
  return null;
}

/** Update an ALREADY-installed operator in place: back onto main (another session may have left a
 *  PR branch checked out), pull, sync keeping the plots extra, refresh the vpi-* commands on PATH
 *  (`uv tool install --editable`, so new dependencies reach them too), restart the service.
 *  Deliberately NOT the install one-liner: re-installing regenerates the macOS LaunchAgent plist and
 *  drops flags added to it (e.g. --print-min-wait). Windows restarts through
 *  deploy\restart-operator-service.ps1, which also stops an old operator still holding the port (a
 *  plain Stop/Start-ScheduledTask left it serving old code) and refuses while a print is running.
 *  Assumes the default checkout ~/vention-printer-interface. */
export function inPlaceUpdateCommand(os: Os): { label: string; command: string } {
  const sync = "uv sync --inexact --extra plots";
  const tool = "uv tool install --editable . --reinstall --force -q";
  if (os === "windows") {
    return {
      label: "Windows (PowerShell)",
      command: `cd $HOME\\vention-printer-interface; git checkout main; git pull --ff-only; cd backend; ${sync}; ${tool}; cd ..; powershell -ExecutionPolicy Bypass -File .\\deploy\\restart-operator-service.ps1`,
    };
  }
  const restart = os === "linux"
    ? "systemctl --user restart vpi-operator.service"
    : "launchctl kickstart -k gui/$(id -u)/com.binderjet.operator";
  return {
    label: os === "linux" ? "Linux" : "macOS",
    command: `cd ~/vention-printer-interface && git checkout main && git pull --ff-only && (cd backend && ${sync} && ${tool}) && ${restart}`,
  };
}

/** Just the vpi-serve / vpi-probe / vpi-monitor commands on PATH, for a checkout whose service is
 *  already set up (or that has none). Editable, so the commands run the checkout's code. */
export function cliInstallCommand(os: Os): { label: string; command: string } {
  if (os === "windows") {
    return { label: "Windows (PowerShell)", command: "uv tool install --editable $HOME\\vention-printer-interface\\backend --reinstall --force; uv tool update-shell" };
  }
  return {
    label: os === "linux" ? "Linux" : os === "mac" ? "macOS" : "macOS / Linux",
    command: "uv tool install --editable ~/vention-printer-interface/backend --reinstall --force && uv tool update-shell",
  };
}

/** What a console ≠ operator mismatch means and what to do. Versions decide the direction; the
 *  same version on different commits can't be ordered here, so reload first, then update. */
export function mismatchAdvice(i: { siteVersion: string; opVersion: string | null }): {
  behind: "operator" | "console" | "unknown"; showCommand: boolean; text: string;
} {
  const op = parse(i.opVersion);
  const site = parse(i.siteVersion);
  const reload = "Reload this page (Cmd/Ctrl+Shift+R) — the browser may be showing a cached console.";
  if (op && site && cmp(op, site) < 0) {
    return { behind: "operator", showCommand: true, text: `The operator (v${i.opVersion}) is older than this console (v${i.siteVersion}). Run this on the operator machine; it restarts itself — then reconnect.` };
  }
  if (op && site && cmp(op, site) > 0) {
    return { behind: "console", showCommand: false, text: `This console (v${i.siteVersion}) is older than the operator (v${i.opVersion}). ${reload} A new release can take a minute or two to reach GitHub Pages.` };
  }
  return { behind: "unknown", showCommand: true, text: `Same version, different commits. ${reload} If it still differs, update the operator:` };
}

/** /relay/status from a `vpi-serve --relay` operator; null when the operator is not a relay. */
export type RelayInfo = {
  relay: true; version?: string | null; build?: string | null; platform?: string | null; link_file?: string | null;
};

export type OpInfo = { version: string | null; build: string | null; platform: string | null };

/** The operator ON THIS COMPUTER — what "console vs operator" compares. Through a relay /api/health
 *  is forwarded to the lab PC, so the relay's own /relay/status is used instead (unknown for older
 *  relays that don't report it: never the lab PC's numbers). */
export function localOperator(health: OpInfo, relay: RelayInfo | null): OpInfo {
  if (!relay) return health;
  return { version: relay.version ?? null, build: relay.build ?? null, platform: relay.platform ?? null };
}

/** The lab PC behind a relay (its forwarded /api/health), or null when this computer is not a relay. */
export function labPc(health: OpInfo, relay: RelayInfo | null): OpInfo | null {
  return relay ? health : null;
}
