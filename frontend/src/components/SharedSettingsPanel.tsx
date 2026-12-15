import { useEffect, useState } from "react";
import { api, type SharedSettingsStatus } from "../lib/api.ts";
import { sharedRows, sharedSummary } from "../lib/shared_settings.ts";

const TONE: Record<string, string> = { ok: "okline", warn: "warnline", neutral: "hint" };

/** Settings › Data and access › Shared settings: what this computer shares through the shared
 *  folder (Dropbox) and the state of each item. Changes from other computers are adopted
 *  automatically, but never during a print — they apply when it ends. */
export function SharedSettingsPanel({ onStatus }: { onStatus?: (s: SharedSettingsStatus | null) => void }) {
  const [st, setSt] = useState<SharedSettingsStatus | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => api.sharedSettings().then((r) => { setSt(r); onStatus?.(r); }).catch(() => { setSt(null); onStatus?.(null); });
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);
  const sum = sharedSummary(st);
  const sync = () => api.sharedSync().then((r) => {
    const parts = [r.pushed.length && `sent ${r.pushed.length}`, r.pulled.length && `took ${r.pulled.length}`, r.deferred.length && `${r.deferred.length} waiting for the print`, r.conflicts.length && `${r.conflicts.length} conflict(s) kept`].filter(Boolean);
    setMsg(parts.length ? parts.join(" · ") : "already in sync"); load();
  }).catch((e) => setMsg(`sync failed: ${e instanceof Error ? e.message : e}`));
  return (
    <div className="grid-gap">
      <div className={TONE[sum.tone]} style={{ marginTop: 0 }}>{sum.text}</div>
      <div className="hint" style={{ marginTop: 0 }}>
        Print settings, priming, speed limits, calibrations and camera settings are kept in one shared folder in Dropbox, so every computer
        uses the same ones. A change made here is sent within a few seconds; changes from another computer are taken automatically — but never
        during a print (they apply when it ends). If two computers change the same thing, the newer change wins and the other is kept as a backup file.
      </div>
      {st?.enabled && (
        <>
          <div className="kv"><span>shared folder</span><span className="v" style={{ wordBreak: "break-all" }}>{st.folder}</span></div>
          <div className="kv"><span>this computer</span><span className="v">{st.machine}</span></div>
          {sharedRows(st).map((r) => (
            <div key={r.item} className="kv"><span>{r.label}</span><span className={`v ${TONE[r.tone]}`} style={{ margin: 0 }}>{r.detail}</span></div>
          ))}
          <div className="row" style={{ gap: 8 }}>
            <button className="cta sm" onClick={sync}>Sync now</button>
            {msg && <span className="hint">{msg}</span>}
          </div>
        </>
      )}
      {st && !st.enabled && <div className="hint">No shared folder: this computer's operator couldn't find the Hot Folder in Dropbox. Start it with <code>--shared-settings "&lt;folder&gt;"</code> or set <code>VPI_SHARED_SETTINGS</code>.</div>}
    </div>
  );
}
