import { useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import type { RelayInfo } from "../lib/update.ts";

/** This computer's operator when it is a `vpi-serve --relay` (its /api/health is then the lab PC's);
 *  null for a normal operator, which 404s /relay/status. Polled, since the relay can be restarted. */
export function useRelay(pollMs = 30_000): RelayInfo | null {
  const [relay, setRelay] = useState<RelayInfo | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => api.relayStatus()
      .then((r) => { if (alive) setRelay(r?.relay ? r : null); })
      .catch(() => { if (alive) setRelay(null); });
    tick();
    const id = setInterval(tick, pollMs);
    return () => { alive = false; clearInterval(id); };
  }, [pollMs]);
  return relay;
}
