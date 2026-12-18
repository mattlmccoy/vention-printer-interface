import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api.ts";
import { idsFromBridge, sendIdsCommand, type IdsAck, type IdsCommand, type IdsStatus } from "../lib/ids_link.ts";

export interface IdsLink {
  status: IdsStatus | null;
  now: number;
  send: (command: IdsCommand, value?: unknown) => Promise<IdsAck>;
}

const POLL_MS = 1000;

/** Live IDS status + commands through the operator's IDS bridge (see lib/ids_link.ts). */
export function useIdsLink(): IdsLink {
  const [status, setStatus] = useState<IdsStatus | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const r = await api.idsStatus();
        if (alive) setStatus(idsFromBridge(r, Date.now()));
      } catch { /* operator unreachable or older than the bridge: keep the last one, it goes stale */ }
      if (alive) setNow(Date.now()); // re-evaluate staleness
    };
    void poll();
    const t = setInterval(poll, POLL_MS);
    return () => { alive = false; clearInterval(t); };
  }, []);
  const send = useCallback((command: IdsCommand, value?: unknown) => sendIdsCommand(api, command, value), []);
  return { status, now, send };
}
