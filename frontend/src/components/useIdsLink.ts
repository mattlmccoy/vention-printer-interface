import { useCallback, useEffect, useRef, useState } from "react";
import { createIdsClient, IDS_CHANNEL, type IdsAck, type IdsCommand, type IdsStatus } from "../lib/ids_link.ts";

export interface IdsLink {
  status: IdsStatus | null;
  now: number;
  send: (command: IdsCommand, value?: unknown) => Promise<IdsAck>;
}

/** Live IDS status + commands over the same-origin BroadcastChannel (see lib/ids_link.ts). */
export function useIdsLink(): IdsLink {
  const [status, setStatus] = useState<IdsStatus | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const client = useRef<ReturnType<typeof createIdsClient> | null>(null);
  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const c = createIdsClient(new BroadcastChannel(IDS_CHANNEL) as unknown as Parameters<typeof createIdsClient>[0], setStatus);
    client.current = c;
    c.hello();
    const tick = setInterval(() => setNow(Date.now()), 1000); // re-evaluate staleness
    return () => { clearInterval(tick); c.close(); client.current = null; };
  }, []);
  const send = useCallback(
    (command: IdsCommand, value?: unknown) =>
      client.current ? client.current.send(command, value) : Promise.resolve({ ok: false, message: "This browser cannot reach the IDS tab." }),
    [],
  );
  return { status, now, send };
}
