import { useEffect, useState } from "react";
import { api, type MeteorSafety } from "../../lib/api.ts";
import { mutedParts, muteLine } from "../../lib/mute.ts";
import { Toggle } from "../Toggle.tsx";
import { ConfirmButton, Result, useAction } from "./ui.tsx";
import { useTabActive } from "./tabActive.ts";

type Part = "rows12" | "rows34" | "all";
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

/** Nozzles › Mute: blank part of a head (Meteor force white) even mid-print, and the opt-in
 *  "E-STOP also stops the heads". Meteor doesn't report what is muted, so this shows what VPI set. */
export function MuteCard({ busy, onChanged }: { busy: boolean; onChanged?: () => void }) {
  const [s, setS] = useState<MeteorSafety | null>(null);
  const [heads, setHeads] = useState<[number, number, number][]>([[1, 1, 1]]);
  const [state, run] = useAction();

  const load = () => api.meteorSafety().then(setS).catch(() => setS(null));
  useEffect(() => {
    api.meteorHealth().then((h) => { if (h.heads?.length) setHeads(h.heads.map((x) => [x.pcc, x.hdc, x.head])); }).catch(() => {});
  }, []);
  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [active]);

  const done = (r: unknown) => { setS(r as MeteorSafety); onChanged?.(); return ""; };
  const mute = (pcc: number, hdc: number, head: number, part: Part, on: boolean) =>
    run(on ? "muting" : "unmuting", () => api.meteorMute({ pcc, hdc, head, part, on, confirm_during_print: busy }), done);
  const confirm = (on: boolean) => busy ? `${on ? "Mute" : "Unmute"} during the print?` : null;
  const anyMuted = (s?.muted.length ?? 0) > 0;

  return (
    <div className="mtr-card">
      <h3>Mute</h3>
      <p className="sub">A muted part prints blank, even mid-print, until you unmute it. Heads fold up; open one to mute its rows.</p>
      {(() => { const list = heads.map(([pcc, hdc, head]) => {
        const m = mutedParts(s, pcc, hdc, head);
        const row = (part: "rows12" | "rows34", label: string) => (
          <ConfirmButton key={part} label={`${m[part] ? "Unmute" : "Mute"} ${label}`} tone={m[part] ? "primary" : ""}
            confirm={confirm(!m[part])} onConfirm={() => mute(pcc, hdc, head, part, !m[part])} />
        );
        return (
          <details className="mtr-fold" key={`${pcc}:${hdc}:${head}`} open={m.rows12 || m.rows34}>
            <summary>Head {head} · HDC {pcc}:{hdc} — <span className={m.rows12 || m.rows34 ? "warn" : ""}>{muteLine(m)}</span></summary>
            <div className="mtr-row">
              {row("rows12", "rows 1–2")}
              {row("rows34", "rows 3–4")}
              {!(m.rows12 && m.rows34) && (
                <ConfirmButton label="Mute whole head" tone="danger" confirm={confirm(true)}
                  onConfirm={() => mute(pcc, hdc, head, "all", true)} />
              )}
            </div>
          </details>
        );
      });
      // Nothing muted: one line instead of a row per head (open it to mute something).
      return anyMuted ? list : (
        <details className="mtr-fold"><summary>All {heads.length} head{heads.length === 1 ? "" : "s"} — nothing muted</summary>{list}</details>
      ); })()}
      {anyMuted && (
        <div className="mtr-row">
          <ConfirmButton label="Unmute all" tone="primary" confirm={busy ? "Unmute everything during the print?" : null}
            onConfirm={() => run("unmuting", () => api.meteorUnmuteAll(busy), done)} />
        </div>
      )}
      <Result state={state} />

      <div className="mtr-sect">
        <div className="t">E-STOP</div>
        <Toggle label="E-STOP also stops the heads" checked={!!s?.estop_stops_head} disabled={!s}
          onChange={(v) => run("saving", () => api.meteorSafetySet(v), done)} />
        <p className="sub">When on, E-STOP also blanks every head at once, aborts the Meteor job and powers the heads off, alongside stopping the gantry. Afterwards, unmute and power the heads back on here.</p>
        {s?.last_estop && (
          <div className="mtr-log">
            {s.last_estop.steps.flatMap((st, i) => [
              <span key={`t${i}`}>{clock(s.last_estop!.t)}</span>,
              <b key={`s${i}`} style={{ color: st.ok ? undefined : "var(--err)" }}>{st.ok ? "ok" : "failed"}</b>,
              <span key={`n${i}`}>{st.step}{st.error ? ` · ${st.error}` : ""}</span>,
            ])}
          </div>
        )}
      </div>
    </div>
  );
}
