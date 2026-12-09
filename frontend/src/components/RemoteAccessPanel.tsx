import { useEffect, useState } from "react";
import { api, type RemoteStatus } from "../lib/api.ts";
import { remoteStateLabel } from "../lib/remote.ts";
import { Toggle } from "./Toggle.tsx";

function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="small" onClick={() => {
      navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500); }).catch(() => {});
    }}>{done ? "copied" : "copy"}</button>
  );
}

/** Settings › Remote access: run the console from anywhere through a Cloudflare tunnel that the lab
 *  PC dials out to (no VPN, no admin), behind a passcode. Managed from the lab PC only. */
export function RemoteAccessPanel() {
  const [st, setSt] = useState<RemoteStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [pass, setPass] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = () => api.remoteStatus().then((s) => { setSt(s); setErr(null); }).catch((e) => setErr(String(e.message ?? e)));
  useEffect(() => { load(); const t = setInterval(load, 2000); return () => clearInterval(t); }, []);

  const act = async (fn: () => Promise<RemoteStatus>, done?: string) => {
    setBusy(true); setMsg(null);
    try { setSt(await fn()); if (done) setMsg(done); } catch (e) { setMsg(String((e as Error).message ?? e)); }
    finally { setBusy(false); }
  };

  if (err && !st) return <div className="lock" style={{ marginTop: 0 }}>Remote access status unavailable: {err}</div>;
  if (!st) return <div className="hint" style={{ marginTop: 0 }}>loading…</div>;

  const on = st.state === "running" || st.state === "starting";
  const label = remoteStateLabel(st);

  return (
    <div className="grid-gap">
      <div className="hint" style={{ marginTop: 0 }}>
        Use this console from any computer, with no VPN. The lab PC opens an outgoing connection to Cloudflare, which gives it a
        web address; visitors to that address must enter the passcode. Whoever has the address and the passcode can move the
        machine and fire the printhead, so keep both private.
      </div>

      {st.via_tunnel && (
        <div className="note">
          You're connected over remote access. Turning it off or changing the passcode can only be done on the lab PC itself.
          <div className="btnrow" style={{ marginTop: 8 }}>
            <button className="small" onClick={() => api.remoteLogout().then(() => location.assign("/remote-login"))}>Log out</button>
          </div>
        </div>
      )}

      <div className="kv">
        <span>status</span>
        <span className="v" style={{ color: st.state === "running" ? "var(--live)" : st.state === "error" ? "var(--err)" : undefined }}>{label}</span>
        <span>address</span>
        <span className="v">
          {st.url ? <><a href={st.url} target="_blank" rel="noreferrer">{st.url}</a> <Copy text={st.url} /></> : "—"}
        </span>
        <span>link file</span>
        <span className="v" style={{ wordBreak: "break-all" }}>{st.link_file}</span>
      </div>
      {st.link_error && <div className="lock" style={{ marginTop: 0 }}>{st.link_error}</div>}
      <div className="hint" style={{ marginTop: 0 }}>
        The address changes each time the tunnel starts. The link file always opens the current one: it's in the experiments folder, so on
        another computer open it from Dropbox.
      </div>

      {!st.cloudflared && (
        <div className="note">
          cloudflared isn't installed on this PC. Install it (no admin needed) with:
          {st.install_hint && <div className="cmdrow" style={{ marginTop: 6, display: "flex", gap: 8, alignItems: "center" }}><code style={{ wordBreak: "break-all" }}>{st.install_hint}</code><Copy text={st.install_hint} /></div>}
        </div>
      )}

      {!st.via_tunnel && (
        <>
          <div className="fields">
            <span>passcode {st.has_passcode ? "(set)" : "(not set)"}</span>
            <input type="password" autoComplete="new-password" placeholder={st.has_passcode ? "new passcode" : "at least 8 characters"}
              value={pass} onChange={(e) => setPass(e.target.value)} />
          </div>
          <div className="btnrow">
            <button className="cta" disabled={busy || pass.length < 8}
              onClick={() => act(() => api.remoteConfig({ passcode: pass }), "Passcode saved. Anyone logged in remotely must log in again.").then(() => setPass(""))}>
              {st.has_passcode ? "Change passcode" : "Set passcode"}
            </button>
          </div>
          <div className="btnrow">
            {on
              ? <button className="cta" disabled={busy} onClick={() => act(api.remoteStop, "Remote access is off.")}>Turn off remote access</button>
              : <button className="cta primary" disabled={busy || !st.has_passcode || !st.cloudflared} onClick={() => act(api.remoteStart)}>Turn on remote access</button>}
            <Toggle label="start with the operator" checked={st.autostart} disabled={busy || !st.has_passcode}
              onChange={(v) => act(() => api.remoteConfig({ autostart: v }))} />
          </div>
          {!st.has_passcode && <div className="hint" style={{ marginTop: 0 }}>Set a passcode first.</div>}
        </>
      )}
      {msg && <div className="hint" style={{ marginTop: 0 }}>{msg}</div>}
      {st.error && <div className="lock" style={{ marginTop: 0 }}>{st.error}</div>}
    </div>
  );
}
