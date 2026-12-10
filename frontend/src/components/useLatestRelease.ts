import { useEffect, useState } from "react";
import { LATEST_VERSION_URL, versionFromInitPy } from "../lib/update.ts";

const TTL_MS = 10 * 60_000;
// One request shared by every caller (banner, Settings row, Update panel), refreshed every 10 min.
let cached: { at: number; p: Promise<string | null> } | null = null;

function fetchLatest(): Promise<string | null> {
  if (!cached || Date.now() - cached.at > TTL_MS) {
    const p = fetch(LATEST_VERSION_URL)
      .then((r) => (r.ok ? r.text() : ""))
      .then(versionFromInitPy)
      .catch(() => null);  // offline / blocked: unknown, never "behind"
    cached = { at: Date.now(), p };
  }
  return cached.p;
}

/** The latest released version on GitHub (main's backend __version__), or null while unknown. */
export function useLatestRelease(): string | null {
  const [latest, setLatest] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => fetchLatest().then((v) => { if (alive) setLatest(v); });
    tick();
    const id = setInterval(tick, TTL_MS);
    return () => { alive = false; clearInterval(id); };
  }, []);
  return latest;
}
