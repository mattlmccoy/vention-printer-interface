import { useEffect, useState } from "react";
import { api, type MeteorHealth } from "../../lib/api.ts";
import { ago, axisPct, headLabel, tempBars } from "../../lib/meteorHealth.ts";
import { Toggle } from "../Toggle.tsx";
import { ConfirmButton, Field, NumIn, Result, useAction } from "./ui.tsx";
import { useTabActive } from "./tabActive.ts";

const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

/** Head health: temperatures (60 min), heads + serials, PrintEngine errors and what VPI did,
 *  pause rules, and the head-power watchdog. Read every 2 s while the tab is open. */
export function HealthPanel() {
  const [h, setH] = useState<MeteorHealth | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => api.meteorHealth().then((r) => { setH(r); setErr(null); }).catch((e: unknown) => setErr(String(e)));
  const active = useTabActive();
  useEffect(() => {
    if (!active) return;  // hidden Meteor tab: keep the last data, don't poll
    load();
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [active]);

  if (!h) return <div className="mtr-card"><div className="mtr-empty">{err ?? "Reading the heads…"}</div></div>;

  const first = h.heads[0] ?? null;
  const real = h.events.filter((e) => e.kind === "error");
  const today = real.filter((e) => new Date(e.t * 1000).toDateString() === new Date(h.now * 1000).toDateString());
  return (
    <>
      <div className="mtr-strip">
        <div className="mtr-stat"><span className="k">Head temperature</span>
          <span className="v">{first?.temp_c != null ? `${first.temp_c.toFixed(1)} °C` : "—"}<small>{first ? headLabel(first.key) : h.discovered ? "no heads answered" : "finding heads…"}</small></span></div>
        <div className="mtr-stat"><span className="k">Heads</span>
          <span className="v">{h.heads.length}<small>read every {h.temp_period_s} s</small></span></div>
        <div className="mtr-stat"><span className="k">Power watchdog</span>
          <span className="v" style={{ color: h.watchdog.armed ? "var(--live)" : undefined }}>{h.watchdog.armed ? "armed" : "off"}<small>{h.watchdog.armed ? `${h.watchdog.timeout_s} s · renewed ${ago(h.now, h.watchdog.last_renewal)}` : "not armed"}</small></span></div>
        <div className="mtr-stat"><span className="k">Errors today</span>
          <span className="v" style={{ color: today.length ? "var(--warn)" : undefined }}>{today.length}<small>{today.filter((e) => e.paused).length} paused the print</small></span></div>
        {h.reachable === false && <div className="mtr-stat"><span className="k">Meteor</span><span className="v" style={{ color: "var(--err)" }}>unreachable<small>{h.error}</small></span></div>}
      </div>

      <div className="mtr-grid">
        <div className="mtr-col">
          <TempCard h={h} />
          <ErrorsCard h={h} />
        </div>
        <div className="mtr-col">
          <RulesCard h={h} onSaved={setH} />
          <WatchdogCard h={h} onSaved={setH} />
          <HeadsCard h={h} onSaved={setH} />
        </div>
      </div>
    </>
  );
}

function TempCard({ h }: { h: MeteorHealth }) {
  const keys = h.heads.map((x) => x.key);
  const [sel, setSel] = useState<string | null>(null);
  const key = sel && keys.includes(sel) ? sel : keys[0] ?? null;
  const limit = h.rules.temp_limit_c;
  if (!key) return <div className="mtr-card"><h3>Temperature · last 60 min</h3><div className="mtr-empty">No head has reported a temperature yet.</div></div>;
  const { bars, lo, hi } = tempBars(h.history, key, h.now, { n: 60, spanS: 3600, limit });
  const hasData = bars.some((b) => b.temp != null);
  return (
    <div className="mtr-card">
      <h3>Temperature · last 60 min</h3>
      <p className="sub">{limit != null ? `Alarm line at ${limit} °C.` : "No temperature limit set."} Each bar is one minute.</p>
      {keys.length > 1 && (
        <div className="mtr-fields" style={{ marginBottom: 12 }}>
          <Field label="Head"><select value={key} onChange={(e) => setSel(e.target.value)}>{keys.map((k) => <option key={k} value={k}>{headLabel(k)}</option>)}</select></Field>
        </div>
      )}
      {!hasData ? <div className="mtr-empty">Collecting readings…</div> : (
        <>
          <div className="mtr-bars" role="img" aria-label={`Head ${key} temperature over the last hour, ${lo} to ${hi} °C`}>
            {limit != null && <i className="limit" style={{ bottom: `${axisPct(limit, lo, hi)}%` }} />}
            {bars.map((b, i) => <span key={i} className={b.temp == null ? "gap" : limit != null && b.temp > limit ? "hot" : i === bars.length - 1 ? "now" : ""} style={{ height: `${Math.max(b.pct, b.temp == null ? 0 : 2)}%` }} title={b.temp == null ? "" : `${clock(b.t)} · ${b.temp.toFixed(1)} °C`} />)}
          </div>
          <div className="mtr-axis"><span>{lo} °C</span><span>60 min ago</span><span>now · {h.heads.find((x) => x.key === key)?.temp_c?.toFixed(1) ?? "—"} °C</span><span>{hi} °C</span></div>
        </>
      )}
    </div>
  );
}

function ErrorsCard({ h }: { h: MeteorHealth }) {
  return (
    <div className="mtr-card">
      <h3>PrintEngine errors &amp; alarms</h3>
      <p className="sub">Since this operator started. Routine messages from harmless reads are left out.</p>
      {h.events.length === 0 ? <div className="mtr-empty">None.</div> : (
        <table className="mtr-table">
          <thead><tr><th>Time</th><th>From Meteor</th><th>What VPI did</th></tr></thead>
          <tbody>
            {h.events.slice(0, 30).map((e, i) => (
              <tr key={i}>
                <td className="num">{clock(e.t)}</td>
                <td>{e.kind === "temperature" ? "Too hot: " : ""}{e.text}</td>
                <td style={{ color: e.paused ? "var(--warn)" : "var(--muted)" }}>{e.action}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function RulesCard({ h, onSaved }: { h: MeteorHealth; onSaved: (h: MeteorHealth) => void }) {
  const [limit, setLimit] = useState<number | null>(h.rules.temp_limit_c ?? 45);
  const [res, run] = useAction();
  const save = (pause: boolean, lim: number | null) =>
    run("Saving", () => api.meteorSetRules(pause, lim).then(onSaved), () => "Saved");
  const limOn = h.rules.temp_limit_c != null;
  return (
    <div className="mtr-card">
      <h3>Rules</h3>
      <p className="sub">They pause the VPI print (motion too) at the next safe point, and only while a print is running.</p>
      <div className="mtr-row">
        <div className="l"><b>Pause on a PrintEngine error</b><span>Any error except routine ones</span></div>
        <Toggle checked={h.rules.pause_on_error} onChange={(v) => save(v, h.rules.temp_limit_c)} title="Pause on a PrintEngine error" />
      </div>
      <div className="mtr-row">
        <div className="l"><b>Pause when a head is too hot</b><span>Checked at every temperature reading</span></div>
        <NumIn value={limit} onChange={setLimit} min={10} max={90} step={0.5} width={72} />
        <span className="mtr-note">°C</span>
        <Toggle checked={limOn} disabled={limit == null} onChange={(v) => save(h.rules.pause_on_error, v ? limit : null)} title="Pause when a head is too hot" />
      </div>
      {limOn && limit !== h.rules.temp_limit_c && limit != null && (
        <div className="mtr-btns"><button className="mtr-btn primary" onClick={() => save(h.rules.pause_on_error, limit)}>Save {limit} °C</button></div>
      )}
      <Result state={res} />
    </div>
  );
}

function WatchdogCard({ h, onSaved }: { h: MeteorHealth; onSaved: (h: MeteorHealth) => void }) {
  const w = h.watchdog;
  const [timeout, setTimeoutS] = useState<number | null>(w.timeout_s);
  const [res, run] = useAction();
  const t = timeout ?? w.timeout_s;
  const valid = t >= 1 && t <= 65;
  return (
    <div className="mtr-card">
      <h3>Head-power watchdog</h3>
      <p className="sub">While armed, this operator renews a timer on the controller every {Math.max(1, t / 4).toFixed(1)} s. If it crashes, the PC sleeps or the network drops, Meteor powers the heads off by itself. Stopping the operator normally disarms it first.</p>
      <div className="mtr-fields">
        <Field label="Timeout (1–65 s)"><NumIn value={timeout} onChange={setTimeoutS} min={1} max={65} step={1} width={72} /></Field>
        {w.armed ? (
          <>
            {timeout !== w.timeout_s && valid && <button className="mtr-btn" onClick={() => run("Updating", () => api.meteorWatchdog(true, t).then(onSaved), () => `Armed at ${t} s`)}>Use {t} s</button>}
            <button className="mtr-btn" onClick={() => run("Disarming", () => api.meteorWatchdog(false, t).then(onSaved), () => "Disarmed")}>Disarm</button>
          </>
        ) : (
          <ConfirmButton label="Arm" tone="primary" disabled={!valid}
            confirm={`Heads power off if this operator stops renewing for ${t} s. Arm?`}
            yes="Arm" onConfirm={() => run("Arming", () => api.meteorWatchdog(true, t).then(onSaved), () => `Armed at ${t} s`)} />
        )}
      </div>
      <div className="mtr-note" style={{ marginTop: 10 }}>
        {w.armed ? `Armed · last renewal ${ago(h.now, w.last_renewal)} · ${w.renewals} renewals` : "Off"}
        {w.last_error ? ` · last error: ${w.last_error}` : ""}
      </div>
      <Result state={res} />
    </div>
  );
}

function HeadsCard({ h, onSaved }: { h: MeteorHealth; onSaved: (h: MeteorHealth) => void }) {
  const [res, run] = useAction();
  return (
    <div className="mtr-card">
      <h3>Heads</h3>
      <p className="sub">Found by asking each driver-board slot for a temperature.</p>
      {h.heads.length === 0 ? <div className="mtr-empty">{h.discovered ? "No head answered." : "Looking…"}</div> : (
        <table className="mtr-table">
          <thead><tr><th>Head</th><th>Temp</th><th>Serial</th></tr></thead>
          <tbody>
            {h.heads.map((x) => (
              <tr key={x.key}>
                <td>{headLabel(x.key)}</td>
                <td className="num">{x.temp_c != null ? `${x.temp_c.toFixed(1)} °C` : "—"}</td>
                <td className="num">{x.serial ?? <span className="mtr-note">not reported by this head</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="mtr-btns" style={{ marginTop: 12 }}>
        <button className="mtr-btn ghost" onClick={() => run("Looking", () => api.meteorRediscover().then(onSaved), () => "Looking for heads again")}>Find heads again</button>
      </div>
      <Result state={res} />
    </div>
  );
}
