import { useEffect, useState } from "react";
import { api } from "../../lib/api.ts";
import { RULE_LABEL, stateText, type MeteorOutputs, type OutputRule } from "../../lib/outputs.ts";
import { ConfirmButton, Result, useAction } from "./ui.tsx";
import { useTabActive } from "./tabActive.ts";

/** Operate › Outputs: the PCC's four spare GPIO outputs. Name what each drives; switch it by hand,
 *  or let a rule drive it (on while printing / during a timed clean). Meteor doesn't report output
 *  state, so the state shown is what VPI last set. */
export function OutputsCard({ busy }: { busy: boolean }) {
  const [o, setO] = useState<MeteorOutputs | null>(null);
  const [names, setNames] = useState<Record<number, string>>({});
  const [state, run] = useAction();

  const load = () => api.meteorOutputs().then((r) => { setO(r); }).catch(() => setO(null));
  const active = useTabActive();
  // hidden Meteor tab: keep the last data, don't poll
  useEffect(() => { if (!active) return; load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [active]);

  const done = (r: unknown) => { setO(r as MeteorOutputs); return ""; };
  const save = (n: number, name: string, rule: OutputRule) =>
    run("saving", () => api.meteorOutputConfig(n, name, rule), done);

  if (!o) return null;
  return (
    <div className="mtr-card">
      <h3>Outputs</h3>
      <p className="sub">The controller's four spare outputs (PCC GPIO). Name what's wired to each; switch it by hand or let a rule drive it. The state shown is what VPI last set.</p>
      <table className="mtr-table">
        <thead><tr><th>out</th><th>wired to</th><th>rule</th><th>state</th><th /></tr></thead>
        <tbody>
          {o.outputs.map((x) => {
            const name = names[x.output] ?? x.name;
            return (
              <tr key={x.output}>
                <td>{x.output}</td>
                <td>
                  <input value={name} placeholder="not wired" maxLength={40} style={{ width: 150 }}
                    onChange={(e) => setNames({ ...names, [x.output]: e.target.value })}
                    onBlur={() => { if (name !== x.name) save(x.output, name, x.rule); }} />
                </td>
                <td>
                  <select value={x.rule} onChange={(e) => save(x.output, name, e.target.value as OutputRule)}>
                    {o.rules.map((r) => <option key={r} value={r}>{RULE_LABEL[r]}</option>)}
                  </select>
                </td>
                <td style={{ color: x.state ? "var(--live)" : undefined, whiteSpace: "nowrap" }}>{stateText(x)}</td>
                <td>
                  {x.rule === "manual" && (
                    <ConfirmButton label={x.state ? "Turn off" : "Turn on"}
                      confirm={busy ? `Switch output ${x.output} during the print?` : null}
                      onConfirm={() => run("switching", () => api.meteorOutputSet(x.output, !x.state, busy), done)} />
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {o.last_error && <div className="mtr-note" style={{ color: "var(--err)" }}>{o.last_error}</div>}
      <Result state={state} />
    </div>
  );
}
