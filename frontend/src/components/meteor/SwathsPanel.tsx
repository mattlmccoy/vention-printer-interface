import { useEffect, useState } from "react";
import { api, type MeteorSwaths } from "../../lib/api.ts";
import { fmtHz, swathProgress } from "../../lib/meteorHealth.ts";
import { EncoderLiveCard } from "../encoder/EncoderLiveCard.tsx";
import { EncoderSweepCard } from "../encoder/EncoderSweepCard.tsx";
import { useTabActive } from "./tabActive.ts";

const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const px = (v: number | null) => (v == null ? "—" : Math.round(v).toLocaleString());

/** Live swaths: the current Meteor job's swaths (MetIndustrial), the encoder, and job events.
 *  Read once a second while the tab is open; nothing here changes the machine. */
export function SwathsPanel() {
  const [d, setD] = useState<MeteorSwaths | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    let live = true;
    const load = () => api.meteorSwaths()
      .then((r) => { if (live) { setD(r); setErr(null); } })
      .catch((e: unknown) => { if (live) setErr(String(e)); });
    load();
    const t = setInterval(load, 1000);
    return () => { live = false; clearInterval(t); };
  }, [active]);

  if (!d) return <div className="mtr-card"><div className="mtr-empty">{err ?? "Reading Meteor…"}</div></div>;
  const prog = swathProgress(d.swaths, d.swaths_required);
  const enc = d.encoder;
  return (
    <>
      <div className="mtr-strip">
        <div className="mtr-stat"><span className="k">Job</span>
          <span className="v">{d.jobid ?? "none"}<small>{d.jobid ? d.job_state ?? "" : "nothing queued in Meteor"}</small></span></div>
        <div className="mtr-stat"><span className="k">Swaths</span>
          <span className="v">{prog.total ? `${prog.printed} of ${prog.total}` : "—"}<small>{prog.current ? `printing swath ${prog.current}` : prog.total ? "printed" : "per layer"}</small></span></div>
        <div className="mtr-stat"><span className="k">Fire frequency</span>
          <span className="v">{fmtHz(enc.frequency_hz)}<small>encoder · last 1 s</small></span></div>
        <div className="mtr-stat"><span className="k">Product detects</span>
          <span className="v">{enc.pd_count != null ? enc.pd_count.toLocaleString() : "—"}<small>since start</small></span></div>
        <div className="mtr-stat"><span className="k">Scan X</span>
          <span className="v">{enc.scan_x_px != null ? `${px(enc.scan_x_px)} px` : "—"}<small>encoder position</small></span></div>
        {err && <div className="mtr-stat"><span className="k">Meteor</span><span className="v" style={{ color: "var(--err)" }}>not answering<small>{err}</small></span></div>}
      </div>

      <div className="mtr-grid">
        <div className="mtr-card">
          <h3>Swaths this layer</h3>
          <p className="sub">Top view, in print order. A swath is loaded once Meteor has sent it to the hardware.</p>
          {d.swaths.length === 0 ? (
            <div className="mtr-empty">
              {d.jobid ? `Meteor lists no swaths for ${d.jobid}${d.swath_result && d.swath_result !== "Success" ? ` (${d.swath_result})` : ""}.`
                : "No job in Meteor. Swaths show up here when a layer is queued."}
            </div>
          ) : (
            <>
              <div className="mtr-progress"><i style={{ width: `${prog.pct}%` }} /></div>
              <div className="mtr-swaths" style={{ marginTop: 14 }}>
                {d.swaths.map((s) => (
                  <div key={s.index} className={`sw ${s.state}`}>
                    <span className="lbl">S{s.index} {s.reverse ? "←" : "→"}</span>
                    <span className="band" title={`${s.state} · Y ${px(s.y_px)} px`}><i /></span>
                  </div>
                ))}
              </div>
              <div className="mtr-legend"><span><i className="printed" />printed</span><span><i className="loaded" />loaded, printing</span><span><i className="waiting" />not loaded</span></div>
            </>
          )}
        </div>
        <div className="mtr-col">
          <div className="mtr-card">
            <h3>Swath details</h3>
            {d.swaths.length === 0 ? <div className="mtr-empty">—</div> : (
              <table className="mtr-table">
                <thead><tr><th>Swath</th><th>Dir</th><th>Y px</th><th>Start px</th><th>Length px</th><th>State</th></tr></thead>
                <tbody>
                  {d.swaths.map((s) => (
                    <tr key={s.index} style={{ color: s.state === "loaded" ? "var(--warn)" : undefined }}>
                      <td className="num">{s.index}</td><td>{s.reverse ? "←" : "→"}</td>
                      <td className="num">{px(s.y_px)}</td><td className="num">{px(s.start_px)}</td><td className="num">{px(s.length_px)}</td>
                      <td style={{ color: s.state === "printed" ? "var(--accent)" : s.state === "loaded" ? "var(--warn)" : "var(--muted)" }}>{s.state === "loaded" ? "printing" : s.state}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="mtr-card">
            <h3>Job events</h3>
            <p className="sub">Pushed by Meteor as jobs start, finish or abort.</p>
            {d.events.length === 0 ? <div className="mtr-empty">None since this operator connected.</div> : (
              <div className="mtr-log">
                {d.events.slice(0, 12).flatMap((e, i) => [
                  <span key={`t${i}`}>{clock(e.t)}</span>, <b key={`s${i}`}>{e.state}</b>, <span key={`j${i}`}>{e.jobid}</span>,
                ])}
              </div>
            )}
          </div>
        </div>
      </div>
      <div style={{ marginTop: 16 }}><EncoderLiveCard /></div>
      <div style={{ marginTop: 16 }}><EncoderSweepCard /></div>
    </>
  );
}
