import { useRef, useState } from "react";
import { api } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import type { BedLayout, PlacementStatus } from "../lib/placement.ts";
import { fmtTick, landsText, nearestTick, resolvePick, RULER, type Picks } from "../lib/ruler.ts";

export const LAYOUT_NAME: Record<BedLayout, string> = { standard: "standard bed", flipped: "flipped bed" };

/** Step 1 of the placement ruler: tape paper down, then print (mockup s2). */
export function RulerPaperStep({ st, gates, onPrinted, onCancel }: {
  st: PlacementStatus; gates: Gates; onPrinted: () => void; onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const layout = st.layout ?? "standard";
  const meteorOk = !st.meteor.error;
  const calibrated = st.layouts?.[layout]?.calibrated ?? false;
  const ready = gates.armed && meteorOk && !gates.printActive;
  const print = () => {
    setBusy(true); setErr(null);
    api.placementRulerPrint().then(onPrinted).catch((e: unknown) => setErr(String((e as Error).message ?? e))).finally(() => setBusy(false));
  };
  return (
    <div className="body ruler-step">
      <h4 className="ruler-h">Step 1 of 2 · Paper</h4>
      <div className="ruler-paper">
        <svg width="230" height="150" viewBox="0 0 230 150" aria-hidden="true">
          <rect x="5" y="20" width="220" height="110" rx="6" fill="var(--bg-deep)" stroke="var(--line-strong)" />
          <circle cx="115" cy="75" r="44" fill="var(--bg)" stroke="var(--line-control)" strokeWidth="2" />
          <rect x="45" y="12" width="140" height="126" fill="#f5f7fa" opacity=".82" />
          <circle cx="115" cy="75" r="44" fill="none" stroke="#7d8996" strokeWidth="2" strokeDasharray="4 3" />
          {[[47, 12, -20], [183, 12, 20], [47, 138, 20], [183, 138, -20]].map(([x, y, a]) => (
            <rect key={`${x}${y}`} x={x - 11} y={y - 4} width="22" height="8" fill="var(--accent)" transform={`rotate(${a} ${x} ${y})`} />
          ))}
        </svg>
        <ol className="plc-steps">
          <li><b>Tape a sheet of plain paper flat over the build cylinder.</b> You should still see the cylinder's rim through it.</li>
          <li>Tape all four corners flat, so the printhead can't catch an edge.</li>
        </ol>
      </div>
      <ul className="ruler-checks">
        <li className={gates.armed ? "ok" : "warn"}>{gates.armed ? "✓" : "✗"} Armed{gates.armed ? "" : " — press ARM to take control"}</li>
        <li className={meteorOk ? "ok" : "warn"}>{meteorOk ? "✓" : "✗"} Meteor connected{meteorOk ? "" : ` — ${st.meteor.error}`}</li>
        <li className="ok">✓ {LAYOUT_NAME[layout][0].toUpperCase() + LAYOUT_NAME[layout].slice(1)} · {`prints at Meteor's Image X${st.meteor.x_mm != null ? ` (${st.meteor.x_mm.toFixed(2)} mm)` : ""}, set in MetIndustrial${calibrated ? " — re-measures the saved placement" : ""}`}</li>
      </ul>
      <div className="row">
        <button className="cta primary" disabled={busy || !ready} onClick={print}>{busy ? "Starting…" : "Paper's down · print the ruler"}</button>
        <button className="cta" disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
      <p className="hint">Prints one pass in paper mode: the pistons and recoater don't move. Your print settings aren't changed.</p>
      {err && <div className="mtr-result">{err}</div>}
    </div>
  );
}

const W = 860, H = 132, X0 = 20, PX = (W - 2 * X0) / (RULER.max - RULER.min);
const xOf = (v: number) => X0 + (v - RULER.min) * PX;

/** The paper ruler as drawn on screen (same ticks and numbers), with the taps marked. */
function RulerSvg({ picks, onTap }: { picks: Picks; onTap: (v: number) => void }) {
  const ref = useRef<SVGSVGElement>(null);
  const tap = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const x = ((e.clientX - r.left) / r.width) * W;
    onTap(nearestTick(RULER.min + (x - X0) / PX));
  };
  const ticks = [];
  for (let v = RULER.min; v <= RULER.max; v++) {
    const len = v % 10 === 0 ? 46 : v % 5 === 0 ? 34 : 20;
    ticks.push(<line key={v} x1={xOf(v)} x2={xOf(v)} y1={18} y2={18 + len} stroke="#111" strokeWidth={v % 5 === 0 ? 1.6 : 1} />);
    if (v % 10 === 0) ticks.push(<text key={`t${v}`} x={xOf(v)} y={86} fontSize={15} textAnchor="middle" fill="#111">{v > 0 ? `+${v}` : v}</text>);
  }
  const marks: [number | null, string, string][] = [[picks.left, "L EDGE", "#5cc8ff"], [picks.right, "R EDGE", "#5cc8ff"], [picks.middle, "MIDDLE", "#ffb454"]];
  return (
    <svg ref={ref} className="ruler-svg" viewBox={`0 0 ${W} ${H}`} onClick={tap} role="img" aria-label="Ruler: tap the tick in the middle of the cylinder">
      <rect x={0} y={0} width={W} height={H} rx={8} fill="#f5f7fa" />
      <line x1={xOf(RULER.min)} x2={xOf(RULER.max)} y1={18} y2={18} stroke="#111" strokeWidth={2} />
      {ticks}
      {marks.map(([v, label, c]) => v == null ? null : (
        <g key={label}>
          <line x1={xOf(v)} x2={xOf(v)} y1={10} y2={H - 26} stroke={c} strokeWidth={3} />
          <rect x={xOf(v) - 30} y={H - 24} width={60} height={18} rx={4} fill={c} />
          <text x={xOf(v)} y={H - 11} fontSize={11} fontWeight={600} textAnchor="middle" fill="#0a0e14">{label}</text>
        </g>
      ))}
    </svg>
  );
}

type Role = keyof Picks;
const ROLE_NAME: Record<Role, string> = { middle: "Middle", left: "Left edge", right: "Right edge" };

/** Step 2 of the placement ruler: tap the middle (and optionally the edges), save (mockups s3–s5). */
export function RulerPickStep({ st, printing, problem, onDone, onReprint }: {
  st: PlacementStatus; printing: boolean; problem?: string | null; onDone: (st: PlacementStatus, saved: boolean) => void; onReprint: () => void;
}) {
  // Meteor can print the page yet never report Printed (lab 2026-12-15: 'ReadyToPrint'): the operator
  // has the paper, so let them read it once they say it printed.
  const [sawIt, setSawIt] = useState(false);
  const blocked = !!problem && !sawIt;
  const [picks, setPicks] = useState<Picks>({ middle: null, left: null, right: null });
  const [role, setRole] = useState<Role>("middle");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ruler = st.ruler!;
  const layout = ruler.layout;
  const dia = ruler.cylinder_diameter_mm;
  const res = resolvePick(picks, dia);
  const set = (v: number) => setPicks((p) => ({ ...p, [role]: nearestTick(v) }));
  const nudge = (d: number) => { const cur = picks[role]; set((cur ?? 0) + d); };

  const describe = (value: number) => {
    const parts = [`middle ${fmtTick(picks.middle)}`];
    if (picks.left != null && picks.right != null) parts.push(`edges ${fmtTick(picks.left)}/${fmtTick(picks.right)}`);
    return `${parts.join(", ")} → ${fmtTick(Math.round(value * 10) / 10)}`;
  };
  const finish = (value: number | null) => {
    setBusy(true); setErr(null);
    api.placementRulerFinish(value, value == null ? "" : describe(value))
      .then((r) => onDone(r, value != null)).catch((e: unknown) => setErr(String((e as Error).message ?? e))).finally(() => setBusy(false));
  };
  const reprint = () => {
    setBusy(true); setErr(null);
    api.placementRulerFinish(null).then(onReprint).catch((e: unknown) => setErr(String((e as Error).message ?? e))).finally(() => setBusy(false));
  };
  const moveText = (v: number) => ruler.predicted && Math.abs(v) >= 0.05
    ? `Saving moves every job on the ${LAYOUT_NAME[layout]} ${Number(Math.abs(v).toFixed(1))} mm ${v > 0 ? "right" : "left"}, so it sits in the middle.`
    : `Saving sets where jobs land on the ${LAYOUT_NAME[layout]}.`;
  const edgeLines = res.width != null && (
    <div className="ruler-lines">
      <span className={res.widthOk ? "ok" : "warn"}>{res.widthOk ? "✓" : "✗"}</span> Edge to edge {Number(res.width.toFixed(1))} mm {res.widthOk
        ? `· the cylinder is ${dia} mm` : `, but the cylinder is ${dia} mm, so an edge tap looks off`}
    </div>
  );

  return (
    <div className="body ruler-step">
      <h4 className="ruler-h">Step 2 of 2 · Read the ruler</h4>
      <p>Look at the paper. <b>Tap the number that sits in the middle of the cylinder.</b> The screen ruler is the one on the paper, drawn the way you see it from the front of the machine.</p>
      {printing && <div className="hint ruler-wait">Printing the ruler… you can read it once the printhead is home.</div>}
      {problem && !sawIt && <div className="err" role="alert">{problem}. If the ruler is NOT on the paper, fix that and use <b>Print another ruler</b> (or Cancel).
        <div className="row" style={{ marginTop: 8 }}><button className="cta" onClick={() => setSawIt(true)}>The ruler is on the paper · read it anyway</button></div></div>}
      <div className="seg ruler-seg">
        {(["middle", "left", "right"] as Role[]).map((r) => (
          <button key={r} className={role === r ? "on" : ""} onClick={() => setRole(r)}>{ROLE_NAME[r]}<span className="v">{fmtTick(picks[r])}</span></button>
        ))}
        <span className="hint">edges are optional: they double-check the middle</span>
      </div>
      <RulerSvg picks={picks} onTap={set} />
      <div className="row ruler-nudge">
        <button className="small" onClick={() => nudge(-1)}>◀ 1 mm</button>
        <span className="ruler-now">{picks[role] == null ? "—" : `${fmtTick(picks[role])} mm`}</span>
        <button className="small" onClick={() => nudge(1)}>1 mm ▶</button>
      </div>

      {res.needsChoice ? (
        <div className="ruler-result warn">
          <div className="big">Your taps disagree by {Number(res.disagree!.toFixed(1))} mm</div>
          <div className="ruler-lines">Middle tap <b>{fmtTick(picks.middle)}</b> · halfway between the edges <b>{fmtTick(res.edgeMid!)}</b></div>
          {edgeLines}
          <div className="ruler-lines">Look at the paper again, or pick which one to trust:</div>
        </div>
      ) : res.value != null ? (
        <div className="ruler-result ok">
          <div className="big">{landsText(res.value, ruler.predicted)}</div>
          <div className="ruler-lines">{moveText(res.value)}</div>
          {res.source === "edges" && picks.middle != null && (
            <div className="ruler-lines"><span className="ok">✓</span> Edges {fmtTick(picks.left)} and {fmtTick(picks.right)} → middle {fmtTick(res.edgeMid!)} · matches your tap</div>
          )}
          {edgeLines}
        </div>
      ) : <div className="hint">Tap the ruler where the middle of the cylinder is.</div>}

      <div className="row">
        {res.needsChoice ? <>
          <button className={`cta${res.recommend === "edges" ? " primary" : ""}`} disabled={busy || printing || blocked} onClick={() => finish(res.edgeMid!)}>Use the edges · {fmtTick(res.edgeMid!)}</button>
          <button className={`cta${res.recommend === "middle" ? " primary" : ""}`} disabled={busy || printing || blocked} onClick={() => finish(picks.middle!)}>Use my middle · {fmtTick(picks.middle)}</button>
        </> : (
          <button className="cta primary" disabled={busy || printing || blocked || res.value == null} onClick={() => finish(res.value)}>Save for the {LAYOUT_NAME[layout]}</button>
        )}
        <button className="cta" disabled={busy || printing} onClick={reprint}>Print another ruler</button>
        <button className="cta" disabled={busy || printing} onClick={() => finish(null)}>Cancel</button>
      </div>
      {err && <div className="mtr-result">{err}</div>}
    </div>
  );
}
