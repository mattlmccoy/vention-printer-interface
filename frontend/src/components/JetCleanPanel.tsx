import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { api, type MeteorTelemetry } from "../lib/api.ts";
import type { StatusPayload } from "../lib/telemetry.ts";
import { jetPanelState, loadMoreOpen, placePanel, saveMoreOpen } from "../lib/jet_panel.ts";
import { loadQuickDefaults, rememberTyped, saveQuickDefaults } from "../lib/quick_actions.ts";
import { maintenanceView } from "../lib/maintenance.ts";
import { AutoSpitRow } from "./meteor/AutoSpitRow.tsx";
import { OverclockNote, useWaveformReport } from "./meteor/Overclock.tsx";

const store = typeof localStorage === "undefined" ? null : localStorage;
const POS_KEY = "vpi.jetPanel.pos";
const SIZE = { w: 300, h: 620 }; // h: tallest state (progress + message), for keeping it on screen

function loadPos(): { x: number; y: number } {
  try {
    const p = JSON.parse(store?.getItem(POS_KEY) ?? "null") as { x: number; y: number } | null;
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) return p;
  } catch { /* fall through to the default */ }
  return { x: 1e6, y: 72 }; // snapped to the right edge
}

/** Jet & clean window (lab 2026-12-15): floats over the console, drag it anywhere, near the
 *  right edge it snaps there. JET fires N spits per nozzle, CLEAN spits continuously for T s at
 *  F Hz, wherever the head is stopped: no spittoon check and no confirm (the position is logged).
 *  Not while a print is printing; a paused print (or NOZZLE MAINTENANCE) is fine. */
export function JetCleanPanel({ status, onClose, docked = false, onToggleDock }: {
  status: StatusPayload | null; onClose: () => void; docked?: boolean; onToggleDock?: () => void;
}) {
  const q = loadQuickDefaults(store);
  const [count, setCount] = useState(String(q.spitCount));
  const [cleanS, setCleanS] = useState(String(q.cleanS));
  const [cleanHz, setCleanHz] = useState(String(q.cleanHz));
  const [tel, setTel] = useState<MeteorTelemetry | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [more, setMore] = useState(() => loadMoreOpen(store));
  const [pos, setPos] = useState(() => placePanel(loadPos(), SIZE, { w: window.innerWidth, h: window.innerHeight }));
  const drag = useRef<{ dx: number; dy: number } | null>(null);
  const [wf] = useWaveformReport();
  const maxHz = wf?.print_max_hz ?? null;
  const [ocOk, setOcOk] = useState(false);  // informed override of the overclock warning

  useEffect(() => {
    let live = true;
    const poll = () => api.meteorTelemetry().then((t) => live && setTel(t)).catch(() => live && setTel(null));
    poll();
    const id = window.setInterval(poll, 1000);
    return () => { live = false; window.clearInterval(id); };
  }, []);
  useEffect(() => {
    const onResize = () => setPos((p) => placePanel(p, SIZE, { w: window.innerWidth, h: window.innerHeight }));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const onDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (docked || (e.target as HTMLElement).closest("button")) return;
    drag.current = { dx: e.clientX - pos.x, dy: e.clientY - pos.y };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    setPos(placePanel({ x: e.clientX - drag.current.dx, y: e.clientY - drag.current.dy }, SIZE, { w: window.innerWidth, h: window.innerHeight }));
  };
  const onUp = () => {
    if (!drag.current) return;
    drag.current = null;
    store?.setItem(POS_KEY, JSON.stringify({ x: pos.snapped ? 1e6 : pos.x, y: pos.y }));
  };

  const clean = tel?.clean ?? null;
  const cleaning = clean?.state === "running";
  const st = jetPanelState({
    printState: status?.print?.state ?? null,
    meteorReachable: tel?.reachable === true,
    positionKnown: tel?.printhead_mm != null,
    cleaning,
  });
  const n = Math.round(Number(count));
  const s = Number(cleanS);
  const hz = Math.round(Number(cleanHz));
  const countOk = n >= 1 && n <= 65535;
  const cleanInputsOk = s >= 0.1 && s <= 120 && hz >= 82 && hz <= 100000;

  const act = (fn: () => Promise<string>) => {
    setBusy(true);
    setMsg(null);
    fn().then((t) => setMsg({ ok: true, text: t }))
      .catch((e: unknown) => setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) }))
      .finally(() => setBusy(false));
  };
  const jet = () => act(async () => {
    saveQuickDefaults(store, { spitCount: n });
    const r = await api.meteorSpit({ count: n, anywhere: true, confirm_during_print: st.duringPrint });
    return `Jetted ×${(r.count ?? n).toLocaleString()} at ${r.position_mm?.toFixed(1) ?? "?"} mm.`;
  });
  const startClean = () => act(async () => {
    saveQuickDefaults(store, { cleanS: s, cleanHz: hz });
    await api.meteorClean({ duration_s: s, freq_hz: hz, anywhere: true, confirm_during_print: st.duringPrint, confirm_overclock: ocOk });
    return `Cleaning for ${s} s at ${hz.toLocaleString()} Hz…`;
  });
  const cancel = () => act(async () => { await api.meteorCleanCancel(); return "Cancelling — stops within about a second."; });
  const mv = status?.print ? maintenanceView(status.print) : null;
  const park = () => act(async () => { await api.printMaintenance(); return "Parking the printhead for maintenance (heater off)…"; });
  const unpark = () => act(async () => { await api.printMaintenanceEnd(); return "Printhead going back."; });
  const pct = clean ? Math.min(100, (100 * clean.fired) / Math.max(1, clean.total)) : 0;

  const field = { display: "grid", gridTemplateColumns: "1fr 96px", alignItems: "center", gap: 8, margin: "0 0 8px" } as const;
  const big = { width: "100%", height: 56, fontSize: 20, letterSpacing: ".12em" } as const;
  return (
    <div data-testid="jet-panel" role={docked ? "region" : "dialog"} aria-label="Jet and clean"
      style={docked
        ? { margin: "12px 0", background: "var(--panel)", border: "1px solid var(--line)", borderRadius: "var(--radius)", padding: 12 }
        : { position: "fixed", left: pos.x, top: pos.y, width: SIZE.w, zIndex: 900, background: "var(--panel)",
          border: "1px solid var(--line-strong)", borderRadius: "var(--radius)", boxShadow: "var(--shadow)", padding: 14 }}>
      <div onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp}
        style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, cursor: docked ? "default" : "move", margin: "-4px 0 10px", userSelect: "none" }}
        title={docked ? undefined : "drag to move · snaps to the right edge"}>
        <b style={{ font: "600 12px var(--font-mono)", letterSpacing: ".09em", textTransform: "uppercase", whiteSpace: "nowrap" }}>Jet &amp; clean</b>
        <span className="row" style={{ gap: 6, alignItems: "center", flexWrap: "nowrap", flexShrink: 0, whiteSpace: "nowrap" }}>
          <span className="muted mono" style={{ fontSize: 12 }}>head {tel?.printhead_mm != null ? `${tel.printhead_mm.toFixed(1)} mm` : "—"}</span>
          {onToggleDock && <button className="small" aria-label={docked ? "float jet and clean" : "dock jet and clean in the sidebar"}
            title={docked ? "Float it over the console" : "Put it in the right sidebar"} onClick={onToggleDock}>{docked ? "⇱" : "⇥"}</button>}
          <button className="small" aria-label="close jet and clean" onClick={onClose}>✕</button>
        </span>
      </div>

      <label style={field}><span>Jet count (per nozzle)</span>
        <input type="number" min={1} max={65535} value={count} onChange={(e) => { setCount(e.target.value); rememberTyped(store, "spitCount", e.target.value); }} /></label>
      <button className="cta" style={big} disabled={!st.jetOk || !countOk || busy} onClick={jet}>JET</button>
      {tel?.base_freq_hz != null && (
        <OverclockNote compact freqHz={tel.base_freq_hz} maxHz={maxHz}
          onUseLimit={(h) => act(async () => { await api.meteorTickleFrequency(h, st.duringPrint); return `Spit frequency set to ${h.toLocaleString()} Hz (JET, auto-spit and idle tickle use it).`; })} />
      )}

      <div style={{ height: 1, background: "var(--line)", margin: "14px 0" }} />

      <label style={field}><span>Clean time (s)</span>
        <input type="number" min={0.1} max={120} step={0.5} value={cleanS} disabled={cleaning} onChange={(e) => { setCleanS(e.target.value); rememberTyped(store, "cleanS", e.target.value); }} /></label>
      <label style={field}><span>Clean frequency (Hz)</span>
        <input type="number" min={82} max={100000} value={cleanHz} disabled={cleaning} onChange={(e) => { setCleanHz(e.target.value); setOcOk(false); rememberTyped(store, "cleanHz", e.target.value); }} /></label>
      {!cleaning && <OverclockNote compact freqHz={hz} maxHz={maxHz} confirmed={ocOk} onConfirm={setOcOk}
        onUseLimit={(h) => { setCleanHz(String(h)); setOcOk(false); rememberTyped(store, "cleanHz", String(h)); }} />}
      {cleaning && clean ? (
        <>
          <button className="cta" style={{ ...big, background: "var(--err-btn)" }} disabled={busy} onClick={cancel}>STOP CLEAN</button>
          <div className="mtr-progress" style={{ marginTop: 8 }}><i style={{ width: `${pct}%` }} /></div>
          <div className="hint" style={{ margin: "4px 0 0" }}>{clean.fired.toLocaleString()} / {clean.total.toLocaleString()} fires</div>
        </>
      ) : (
        <button className="cta" style={big} disabled={!st.cleanOk || !cleanInputsOk || busy || (maxHz != null && hz > maxHz && !ocOk)} onClick={startClean}>CLEAN</button>
      )}

      <div style={{ height: 1, background: "var(--line)", margin: "14px 0 8px" }} />
      {/* parked: the way out stays on screen even with the extras collapsed */}
      {mv?.banner && <div className="hint" data-testid="jet-maintenance" style={{ margin: "0 0 8px" }}>{mv.banner}</div>}
      {mv?.done && <button className="cta primary" style={{ width: "100%", marginBottom: 8 }} disabled={busy} onClick={unpark}>DONE — HEAD BACK</button>}
      <button className="small" aria-expanded={more} data-testid="jet-more"
        style={{ width: "100%", display: "flex", justifyContent: "space-between", background: "transparent", border: "none", padding: "4px 0", cursor: "pointer" }}
        onClick={() => { setMore(!more); saveMoreOpen(store, !more); }}>
        <span>Maintenance &amp; auto-spit</span><span aria-hidden>{more ? "▾" : "▸"}</span>
      </button>
      {more && (
        <div style={{ marginTop: 8 }}>
          {mv?.button && <button className="cta" style={{ width: "100%" }} disabled={busy}
            title="Heater off, printhead to the maintenance position (during a print: after the pass in flight)" onClick={park}>NOZZLE MAINTENANCE</button>}
          <div style={{ marginTop: 12 }}><AutoSpitRow /></div>
        </div>
      )}

      {st.why && <div className="hint" style={{ marginTop: 10, color: "var(--warn)" }}>{st.why}</div>}
      {msg && <div className={msg.ok ? "hint" : "errline"} style={{ marginTop: 10 }}>{msg.text}</div>}
      {clean && !cleaning && clean.state === "failed" && <div className="errline" style={{ marginTop: 6 }}>Last clean failed: {clean.error}</div>}
    </div>
  );
}
