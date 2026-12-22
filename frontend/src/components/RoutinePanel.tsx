import { useEffect, useState } from "react";
import { api, type PrintSettingsPayload } from "../lib/api.ts";
import type { Gates } from "../lib/format.ts";
import type { Call } from "./views/types.ts";
import { NumberField } from "./NumberField.tsx";
import { feedRatioLabel, type PrintSettings } from "../lib/print_settings.ts";
import { parseSettingsFile, planChanges } from "../lib/settings_file.ts";
import { Toggle } from "./Toggle.tsx";
import { readSpitting, type SpitDraft } from "../lib/spitting.ts";

/** Edit the print routine (thin precoat, printing multi-pass, postcoat) plus the heater-exposure
 *  inputs, and show the backend-computed IPA exposure readout. The thick precoats live in the
 *  priming routine now, so they are not edited here. Fetches the resolved print_settings, patches
 *  with api.setPrintSettings, and re-reads the exposure from each response. */

interface PhaseDraft { n_layers: number; layer_thickness_mm: number; feed_thickness_mm: number }
interface Speeds {
  part_speed: number; part_accel: number; feed_speed: number; feed_accel: number;
  printhead_speed: number; printhead_accel: number; recoater_speed: number; recoater_accel: number;
}
const AXIS_SPEEDS: readonly [keyof Speeds, keyof Speeds, string, string, string][] = [
  ["part_speed", "part_accel", "build", "0.1", "1"],
  ["feed_speed", "feed_accel", "feed", "0.1", "1"],
  ["printhead_speed", "printhead_accel", "printhead", "1", "10"],
  ["recoater_speed", "recoater_accel", "recoater", "1", "10"],
];
interface Draft {
  thin_precoat: PhaseDraft;
  postcoat: PhaseDraft; // N postcoat layers × layer height (just like precoats), when enabled
  printing_feed_thickness_mm: number; // feed advance per printing layer (the powder supply)
  recoater_return_mm: number;
  heater_start_mm: number;
  heater_speed: number; // manual override of the computed exposure sweep speed (unachievable now)
  heater_accel: number; // recoater acceleration during the heater sweep
  // Per-axis speed / acceleration for the PRINTING phase (drives the print-layer set_speed/set_accel
  // steps). Clamped to each axis's safety limit on save.
  printing_part_speed: number; printing_part_accel: number;
  printing_feed_speed: number; printing_feed_accel: number;
  printing_printhead_speed: number; printing_printhead_accel: number;
  printing_recoater_speed: number; printing_recoater_accel: number;
  part_max_mm: number;
  n_jet_passes: number;
  printhead_multipass_return_mm: number;
  printhead_start_mm: number;
  feed_backlash_mm: number;
  feed_clear_mm: number;
  purge_dwell_s: number;
  purge_position_mm: number | null;
  bed_layout: string;
  flip_spread_start_mm: number | null;
  flip_spread_end_mm: number | null;
  flip_capture_mm: number | null;
  flip_printhead_end_mm: number | null;
  flip_heater_start_mm: number | null;
  flip_heater_end_mm: number | null;
  flip_reseat_before_jet: boolean;
  purge_mode: string;
  purge_every_n_layers: number;
  spit: SpitDraft;
  meteor_on: boolean; // read-only: spits only fire with Meteor control on
  pre_heater_drop_mm: number;
  postcoat_enabled: boolean;
  target_carbon_wt: number;
  part_area_mm2: number;
  heater_section_power_w: number;
  // ---- advanced (full surface) ----
  precoat_speeds: Speeds;   // thin_precoat per-axis speed/accel
  postcoat_speeds: Speeds;  // postcoat per-axis speed/accel
  // machine geometry — absolute positions (rarely changed once commissioned)
  feed_end_mm: number;
  recoater_home_mm: number;
  recoater_end_mm: number;
  heater_home_mm: number;
  heater_end_mm: number;
  printhead_home_mm: number;
  printhead_end_mm: number;
  // timing / misc
  settle_s: number;
  feed_fast_speed: number;
  feed_fast_accel: number;
  n_heater_passes: number;
  capture_stages: boolean;
  capture_recoater_mm: number;
  capture_settle_s: number;
  capture_clearance_mm: number;
}

function speedsOf(phase: Record<string, unknown>): Speeds {
  const g = (k: keyof Speeds, fb: number) => n(phase[k], fb);
  return {
    part_speed: g("part_speed", 2.5), part_accel: g("part_accel", 15),
    feed_speed: g("feed_speed", 2.5), feed_accel: g("feed_accel", 15),
    printhead_speed: g("printhead_speed", 100), printhead_accel: g("printhead_accel", 500),
    recoater_speed: g("recoater_speed", 100), recoater_accel: g("recoater_accel", 500),
  };
}

function n(v: unknown, fb = 0): number { return typeof v === "number" && Number.isFinite(v) ? v : fb; }
function rnd(v: number, d = 2): number { return Number.isFinite(v) ? Number(v.toFixed(d)) : 0; }
function phaseOf(plan: Record<string, unknown>, key: string): PhaseDraft {
  const p = (plan[key] ?? {}) as Record<string, unknown>;
  return { n_layers: n(p.n_layers), layer_thickness_mm: n(p.layer_thickness_mm), feed_thickness_mm: n(p.feed_thickness_mm) };
}
function readDraft(plan: Record<string, unknown>): Draft {
  const pr = (plan.printing ?? {}) as Record<string, unknown>;
  return {
    thin_precoat: phaseOf(plan, "thin_precoat"),
    postcoat: phaseOf(plan, "postcoat"),
    printing_feed_thickness_mm: phaseOf(plan, "printing").feed_thickness_mm,
    recoater_return_mm: n(plan.recoater_return_mm, 350),
    heater_start_mm: n(plan.heater_start_mm, 425),
    heater_speed: n(plan.heater_speed, 50),
    heater_accel: n(plan.heater_accel, 250),
    printing_part_speed: n(pr.part_speed, 2.5), printing_part_accel: n(pr.part_accel, 15),
    printing_feed_speed: n(pr.feed_speed, 2.5), printing_feed_accel: n(pr.feed_accel, 15),
    printing_printhead_speed: n(pr.printhead_speed, 100), printing_printhead_accel: n(pr.printhead_accel, 500),
    printing_recoater_speed: n(pr.recoater_speed, 100), printing_recoater_accel: n(pr.recoater_accel, 500),
    part_max_mm: n(plan.part_max_mm, 72),
    n_jet_passes: n(plan.n_jet_passes, 1),
    printhead_multipass_return_mm: n(plan.printhead_multipass_return_mm, 250),
    printhead_start_mm: n(plan.printhead_start_mm, 250),
    feed_backlash_mm: n(plan.feed_backlash_mm),
    feed_clear_mm: n(plan.feed_clear_mm, 0.5),
    purge_dwell_s: n(plan.purge_dwell_s),
    purge_position_mm: typeof plan.purge_position_mm === "number" ? plan.purge_position_mm : null,
    bed_layout: plan.bed_layout === "flipped" ? "flipped" : "standard",
    flip_spread_start_mm: typeof plan.flip_spread_start_mm === "number" ? plan.flip_spread_start_mm : null,
    flip_spread_end_mm: typeof plan.flip_spread_end_mm === "number" ? plan.flip_spread_end_mm : null,
    flip_capture_mm: typeof plan.flip_capture_mm === "number" ? plan.flip_capture_mm : null,
    flip_printhead_end_mm: typeof plan.flip_printhead_end_mm === "number" ? plan.flip_printhead_end_mm : null,
    flip_heater_start_mm: typeof plan.flip_heater_start_mm === "number" ? plan.flip_heater_start_mm : null,
    flip_heater_end_mm: typeof plan.flip_heater_end_mm === "number" ? plan.flip_heater_end_mm : null,
    flip_reseat_before_jet: plan.flip_reseat_before_jet === true,
    purge_mode: typeof plan.purge_mode === "string" ? (plan.purge_mode as string) : "per_layer",
    purge_every_n_layers: n(plan.purge_every_n_layers, 5),
    spit: readSpitting(plan),
    meteor_on: plan.meteor_control === true,
    pre_heater_drop_mm: n(plan.pre_heater_drop_mm),
    postcoat_enabled: typeof plan.postcoat_enabled === "boolean" ? plan.postcoat_enabled : true,
    target_carbon_wt: n(plan.target_carbon_wt),
    part_area_mm2: n(plan.part_area_mm2),
    heater_section_power_w: n(plan.heater_section_power_w),
    precoat_speeds: speedsOf((plan.thin_precoat ?? {}) as Record<string, unknown>),
    postcoat_speeds: speedsOf((plan.postcoat ?? {}) as Record<string, unknown>),
    feed_end_mm: n(plan.feed_end_mm, 145),
    recoater_home_mm: n(plan.recoater_home_mm, 5),
    recoater_end_mm: n(plan.recoater_end_mm, 950),
    heater_home_mm: n(plan.heater_home_mm, 5),
    heater_end_mm: n(plan.heater_end_mm, 600),
    printhead_home_mm: n(plan.printhead_home_mm, 5),
    printhead_end_mm: n(plan.printhead_end_mm, 900),
    settle_s: n(plan.settle_s, 0.4),
    feed_fast_speed: n(plan.feed_fast_speed, 5),
    feed_fast_accel: n(plan.feed_fast_accel, 30),
    n_heater_passes: n(plan.n_heater_passes, 1),
    capture_stages: typeof plan.capture_stages === "boolean" ? plan.capture_stages : false,
    capture_recoater_mm: n(plan.capture_recoater_mm),
    capture_settle_s: n(plan.capture_settle_s, 0.3),
    capture_clearance_mm: n(plan.capture_clearance_mm, 1),
  };
}

export function RoutinePanel({ gates, call, printingDropMm }: { gates: Gates; call: Call; printingDropMm?: number | null }) {
  const [p, setP] = useState<PrintSettingsPayload | null>(null);
  const [d, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    let live = true;
    // keep an unsaved draft across a reload (connection blip) instead of wiping it
    api.printSettings().then((x) => { if (live) { setP(x); if (!dirty) setDraft(readDraft(x.plan)); } }).catch(() => {});
    return () => { live = false; };
  }, [gates.reachable]);
  const ok = gates.controllable && !gates.printActive;
  const setD = (patch: Partial<Draft>) => d && (setDraft({ ...d, ...patch }), setDirty(true));
  const setPh = (key: "thin_precoat" | "postcoat", patch: Partial<PhaseDraft>) => d && setD({ [key]: { ...d[key], ...patch } } as Partial<Draft>);
  const save = () => d && call("set routine", () => {
    const patch = {
      thin_precoat: { ...d.thin_precoat, ...d.precoat_speeds },
      printing: {
        feed_thickness_mm: d.printing_feed_thickness_mm,
        part_speed: d.printing_part_speed, part_accel: d.printing_part_accel,
        feed_speed: d.printing_feed_speed, feed_accel: d.printing_feed_accel,
        printhead_speed: d.printing_printhead_speed, printhead_accel: d.printing_printhead_accel,
        recoater_speed: d.printing_recoater_speed, recoater_accel: d.printing_recoater_accel,
      },
      recoater_return_mm: d.recoater_return_mm,
      heater_start_mm: d.heater_start_mm,
      heater_speed: d.heater_speed,
      heater_accel: d.heater_accel,
      part_max_mm: d.part_max_mm,
      n_jet_passes: d.n_jet_passes,
      printhead_multipass_return_mm: d.printhead_multipass_return_mm,
      printhead_start_mm: d.printhead_start_mm,
      feed_backlash_mm: d.feed_backlash_mm,
      feed_clear_mm: d.feed_clear_mm,
      purge_dwell_s: d.purge_dwell_s,
      purge_position_mm: d.purge_position_mm,
      bed_layout: d.bed_layout,
      flip_spread_start_mm: d.flip_spread_start_mm,
      flip_spread_end_mm: d.flip_spread_end_mm,
      flip_capture_mm: d.flip_capture_mm,
      flip_printhead_end_mm: d.flip_printhead_end_mm,
      flip_heater_start_mm: d.flip_heater_start_mm,
      flip_heater_end_mm: d.flip_heater_end_mm,
      flip_reseat_before_jet: d.flip_reseat_before_jet,
      purge_mode: d.purge_mode,
      purge_every_n_layers: d.purge_every_n_layers,
      ...d.spit,
      pre_heater_drop_mm: d.pre_heater_drop_mm,
      postcoat_enabled: d.postcoat_enabled,
      postcoat: { ...d.postcoat, ...d.postcoat_speeds },
      target_carbon_wt: d.target_carbon_wt,
      part_area_mm2: d.part_area_mm2,
      heater_section_power_w: d.heater_section_power_w,
      feed_end_mm: d.feed_end_mm,
      recoater_home_mm: d.recoater_home_mm,
      recoater_end_mm: d.recoater_end_mm,
      heater_home_mm: d.heater_home_mm,
      heater_end_mm: d.heater_end_mm,
      printhead_home_mm: d.printhead_home_mm,
      printhead_end_mm: d.printhead_end_mm,
      settle_s: d.settle_s,
      feed_fast_speed: d.feed_fast_speed,
      feed_fast_accel: d.feed_fast_accel,
      n_heater_passes: d.n_heater_passes,
      capture_stages: d.capture_stages,
      capture_recoater_mm: d.capture_recoater_mm,
      capture_settle_s: d.capture_settle_s,
      capture_clearance_mm: d.capture_clearance_mm,
    };
    return api.setPrintSettings(patch).then((np) => { setP(np); setDraft(readDraft(np.plan)); setDirty(false); });
  });
  const speedRows = (sp: Speeds, set: (patch: Partial<Speeds>) => void) =>
    AXIS_SPEEDS.map(([sk, ak, label, sstep, astep]) => (
      <div className="rp-row" key={label}><span>{label} (mm/s · mm/s²)</span><span className="rv">
        <NumberField step={sstep} value={sp[sk]} disabled={!ok} style={{ width: 58 }} onChange={(v) => set({ [sk]: v } as Partial<Speeds>)} /> / <NumberField step={astep} value={sp[ak]} disabled={!ok} style={{ width: 62 }} onChange={(v) => set({ [ak]: v } as Partial<Speeds>)} />
      </span></div>
    ));
  const pos = (label: string, key: keyof Draft, title?: string) => (
    <div className="rp-row"><span data-tip={title}>{label}</span><span className="rv"><NumberField value={d![key] as number} disabled={!ok} onChange={(v) => setD({ [key]: v } as Partial<Draft>)} /></span></div>
  );
  if (!p || !d) return <div className="hint">loading routine…</div>;
  const exp = p.exposure;
  // The printing drop is picked on the Print page (not edited here), maybe unsaved: the feed ratio
  // must read THAT, not the saved plan (Matt 2026-12-21: 0.2 mm layers showed the 0.1 mm ratio).
  const printingDrop = printingDropMm ?? n(((p.plan?.printing ?? {}) as Record<string, unknown>).layer_thickness_mm);
  const ratio = (feed: number, drop: number) => {
    const t = feedRatioLabel(feed, drop);
    return t ? <span className={t.includes("too little") ? "warnline" : "hint"} style={{ marginLeft: 6 }}>{t}</span> : null;
  };
  return (
    <>
      <div className="rp-grid">
        <div className="rp-card">
          <h4>powder handling</h4>
          <div className="rp-row"><span data-tip="Thin precoat layers laid before printing: how many × how far the BUILD piston drops for each (mm).">thin precoat · layers × build drop (mm)</span><span className="rv"><NumberField value={d.thin_precoat.n_layers} disabled={!ok} style={{ width: 46 }} onChange={(v) => setPh("thin_precoat", { n_layers: v })} /> × <NumberField step="0.1" value={d.thin_precoat.layer_thickness_mm} disabled={!ok} style={{ width: 64 }} onChange={(v) => setPh("thin_precoat", { layer_thickness_mm: v })} /></span></div>
          <div className="rp-row"><span data-tip="How far the FEED piston rises for each thin-precoat layer (mm). Must be well above that layer's build drop (2.5× or more for precoats); at 1:1 the build short-shots. Not priming's thick precoats.">thin precoat · feed per layer (mm)</span><span className="rv"><NumberField step="0.1" value={d.thin_precoat.feed_thickness_mm} disabled={!ok} onChange={(v) => setPh("thin_precoat", { feed_thickness_mm: v })} />{ratio(d.thin_precoat.feed_thickness_mm, d.thin_precoat.layer_thickness_mm)}</span></div>
          <div className="rp-row"><span data-tip="How far the FEED piston rises for each printing layer (mm). The printing build drop comes from the job (its slicer layer height). Keep the feed at least 2× that drop.">printing · feed per layer (mm)</span><span className="rv"><NumberField step="0.1" value={d.printing_feed_thickness_mm} disabled={!ok} onChange={(v) => setD({ printing_feed_thickness_mm: v })} />{ratio(d.printing_feed_thickness_mm, printingDrop)}</span></div>
          <div className="rp-row"><span data-tip="Absolute recoater position (mm) it returns to after spreading a precoat layer (not fully home).">recoater return (mm)</span><span className="rv"><NumberField value={d.recoater_return_mm} disabled={!ok} onChange={(v) => setD({ recoater_return_mm: v })} /></span></div>
          <div className="rp-row"><span data-tip="Anti-backlash: drops the feed piston this much BEFORE the recoater spread, then the post-spread feed-up returns it from below to take up mechanical slop. 0 = off.">feed backlash (mm)</span><span className="rv"><NumberField step="0.1" value={d.feed_backlash_mm} disabled={!ok} onChange={(v) => setD({ feed_backlash_mm: v })} /></span></div>
          <div className="rp-row"><span data-tip="After each printing layer's spread, drops the feed piston this much before the printhead passes over it, so the heads never meet powder. The next feed-up adds it back. Waits for the spread to finish first. Skipped while overlap moves (Print settings) is on. 0 = off.">feed clearance (mm)</span><span className="rv"><NumberField step="0.1" value={d.feed_clear_mm} disabled={!ok} onChange={(v) => setD({ feed_clear_mm: v })} /></span></div>
          <div className="rp-row"><span data-tip="Spread capping layers over the finished part after the last printing layer.">postcoat</span><span className="rv"><Toggle checked={d.postcoat_enabled} disabled={!ok} onChange={(v) => setD({ postcoat_enabled: v })} /></span></div>
          {d.postcoat_enabled && <>
            <div className="rp-row"><span data-tip="Number of postcoat layers × the layer height — just like precoats. The part is held; each layer feeds + spreads powder to cap the build.">postcoat (n × mm)</span><span className="rv"><NumberField value={d.postcoat.n_layers} disabled={!ok} style={{ width: 46 }} onChange={(v) => setPh("postcoat", { n_layers: v })} /> × <NumberField step="0.1" value={d.postcoat.layer_thickness_mm} disabled={!ok} style={{ width: 64 }} onChange={(v) => setPh("postcoat", { layer_thickness_mm: v })} /></span></div>
            <div className="rp-row"><span data-tip="Powder fed up per postcoat layer (mm) before each capping spread.">postcoat feed (mm)</span><span className="rv"><NumberField step="0.1" value={d.postcoat.feed_thickness_mm} disabled={!ok} onChange={(v) => setPh("postcoat", { feed_thickness_mm: v })} /></span></div>
          </>}
          <div className="rp-note">Thick precoats live in the Priming routine, not here.</div>
        </div>

        <div className="rp-card">
          <h4>bed layout</h4>
          <div className="rp-row"><span data-tip="Flipped: the LEFT cylinder (motor 2) is the build and the middle one (motor 1) the feed. The recoater spreads right to left and the printhead jets only over the left cylinder. Standard is unchanged.">flipped bed</span><span className="rv"><Toggle checked={d.bed_layout === "flipped"} disabled={!ok} onChange={(v) => setD({ bed_layout: v ? "flipped" : "standard" })} /></span></div>
          {d.bed_layout === "flipped" && (<>
            <div className="rp-row"><span data-tip="Recoater position RIGHT of the feed (motor 1) where each spread starts. Jog the recoater there and read it.">spread start (recoater, mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder="measure" value={d.flip_spread_start_mm ?? ""} disabled={!ok} onChange={(e) => setD({ flip_spread_start_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
            <div className="rp-row"><span data-tip="Recoater position past the LEFT cylinder (over the overflow catch) where each spread ends.">spread end (recoater, mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder="measure" value={d.flip_spread_end_mm ?? ""} disabled={!ok} onChange={(e) => setD({ flip_spread_end_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
            <div className="rp-row"><span data-tip="Recoater position that puts the science camera over the left cylinder.">camera pose (recoater, mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder="measure" value={d.flip_capture_mm ?? ""} disabled={!ok} onChange={(e) => setD({ flip_capture_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
            <div className="rp-row"><span data-tip="Printhead position just past the left cylinder's far edge — where each jet pass stops.">jet end (printhead, mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder="measure" value={d.flip_printhead_end_mm ?? ""} disabled={!ok} onChange={(e) => setD({ flip_printhead_end_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
            <div className="rp-row"><span data-tip="Heater sweep start over the left cylinder (only needed with the heater on).">heater start (recoater, mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder="measure" value={d.flip_heater_start_mm ?? ""} disabled={!ok} onChange={(e) => setD({ flip_heater_start_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
            <div className="rp-row"><span data-tip="Heater sweep end over the left cylinder (only needed with the heater on).">heater end (recoater, mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder="measure" value={d.flip_heater_end_mm ?? ""} disabled={!ok} onChange={(e) => setD({ flip_heater_end_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
            <div className="rp-row"><span data-tip="Raise the build back up to the layer plane before jetting (reverses the piston, so backlash applies). Off: the head jets one layer lower.">re-seat before jet</span><span className="rv"><Toggle checked={d.flip_reseat_before_jet} disabled={!ok} onChange={(v) => setD({ flip_reseat_before_jet: v })} /></span></div>
          </>)}
        </div>
        <div className="rp-card">
          <h4>multipass</h4>
          <div className="rp-row"><span data-tip="prints each layer N times without dropping the build piston">passes / layer</span><span className="rv"><NumberField value={d.n_jet_passes} disabled={!ok} onChange={(v) => setD({ n_jet_passes: v })} /></span></div>
          <div className="rp-row"><span data-tip="Between multipass passes the printhead returns only to here instead of home (saves travel); it still returns home on the last pass.">multipass return (mm)</span><span className="rv"><NumberField value={d.printhead_multipass_return_mm} disabled={!ok} onChange={(v) => setD({ printhead_multipass_return_mm: v })} /></span></div>
          <div className="rp-row"><span data-tip="Where the printhead parks at the start of every print (after the setup homing), before layer 1.">printhead start (mm)</span><span className="rv"><NumberField value={d.printhead_start_mm} disabled={!ok} onChange={(v) => setD({ printhead_start_mm: v })} /></span></div>
        </div>

        <div className="rp-card">
          <h4>axis motion · printing</h4>
          <div className="rp-note" style={{ marginTop: 0 }}>speed / accel per axis for printing layers — clamped to each axis's safety limit on save.</div>
          <div className="rp-row"><span data-tip="Build-piston speed / acceleration during printing layers (mm/s · mm/s²).">build (mm/s · mm/s²)</span><span className="rv"><NumberField step="0.1" value={d.printing_part_speed} disabled={!ok} style={{ width: 60 }} onChange={(v) => setD({ printing_part_speed: v })} /> / <NumberField step="1" value={d.printing_part_accel} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ printing_part_accel: v })} /></span></div>
          <div className="rp-row"><span data-tip="Feed-piston speed / acceleration during printing layers (mm/s · mm/s²).">feed (mm/s · mm/s²)</span><span className="rv"><NumberField step="0.1" value={d.printing_feed_speed} disabled={!ok} style={{ width: 60 }} onChange={(v) => setD({ printing_feed_speed: v })} /> / <NumberField step="1" value={d.printing_feed_accel} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ printing_feed_accel: v })} /></span></div>
          <div className="rp-row"><span data-tip="Printhead-gantry speed / acceleration during printing layers (mm/s · mm/s²).">printhead (mm/s · mm/s²)</span><span className="rv"><NumberField step="1" value={d.printing_printhead_speed} disabled={!ok} style={{ width: 60 }} onChange={(v) => setD({ printing_printhead_speed: v })} /> / <NumberField step="10" value={d.printing_printhead_accel} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ printing_printhead_accel: v })} /></span></div>
          <div className="rp-row"><span data-tip="Recoater-gantry speed / acceleration during printing layers (mm/s · mm/s²).">recoater (mm/s · mm/s²)</span><span className="rv"><NumberField step="1" value={d.printing_recoater_speed} disabled={!ok} style={{ width: 60 }} onChange={(v) => setD({ printing_recoater_speed: v })} /> / <NumberField step="10" value={d.printing_recoater_accel} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ printing_recoater_accel: v })} /></span></div>
        </div>

        <div className="rp-card">
          <h4>heat</h4>
          <div className="rp-row"><span data-tip="Absolute recoater position (mm) where the IR heater sweep begins.">heater start (mm)</span><span className="rv"><NumberField value={d.heater_start_mm} disabled={!ok} onChange={(v) => setD({ heater_start_mm: v })} /></span></div>
          <div className="rp-row"><span data-tip="Manual recoater sweep speed during the heater pass — overrides the computed exposure sweep (unachievable on current hardware).">heater speed (mm/s)</span><span className="rv"><NumberField step="1" value={d.heater_speed} disabled={!ok} onChange={(v) => setD({ heater_speed: v })} /></span></div>
          <div className="rp-row"><span data-tip="Recoater acceleration during the heater sweep (paired with heater speed).">heater accel (mm/s²)</span><span className="rv"><NumberField step="10" value={d.heater_accel} disabled={!ok} onChange={(v) => setD({ heater_accel: v })} /></span></div>
          <div className="rp-row"><span data-tip="Extra build-piston drop (mm) before the heater sweep, raised back after — net descent stays one layer. 0 = off.">pre-heater drop (mm)</span><span className="rv"><NumberField step="0.1" value={d.pre_heater_drop_mm} disabled={!ok} onChange={(v) => setD({ pre_heater_drop_mm: v })} /></span></div>
        </div>

        <div className="rp-card">
          <h4>nozzle spitting &amp; purge</h4>
          <div className="rp-row"><span data-tip="Firing is external, so this holds the printhead for this many seconds before a jet pass — a window for the printhead controller to purge. 0 = off.">purge dwell (s)</span><span className="rv"><NumberField step="0.1" value={d.purge_dwell_s} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ purge_dwell_s: v })} /></span></div>
          <div className="rp-row"><span data-tip="Absolute printhead position (mm) of the spittoon: where the head spits and the purge dwell holds. Blank = use the printhead start position. Below the printhead home (5 mm) the home is used: the head never reaches 0 mm mid-print.">purge position (mm)</span><span className="rv"><input type="text" style={{ width: 80, textAlign: "right" }} placeholder={`${d.printhead_start_mm} (start)`} value={d.purge_position_mm ?? ""} disabled={!ok} onChange={(e) => setD({ purge_position_mm: e.target.value === "" ? null : Number(e.target.value) })} /></span></div>
          <div className="rp-row" style={{ alignItems: "flex-start" }}><span data-tip="How often the nozzle-purge dwell runs: every jet pass, once per layer, or every N layers.">frequency</span><span className="seg">{([["every_pass", "every pass"], ["per_layer", "per layer"], ["every_n_layers", "every N"]] as const).map(([m, lbl]) => <button key={m} type="button" className={`small${d.purge_mode === m ? " on" : ""}`} aria-pressed={d.purge_mode === m} disabled={!ok} onClick={() => setD({ purge_mode: m })}>{lbl}</button>)}</span></div>
          {d.purge_mode === "every_n_layers" && <div className="rp-row"><span data-tip="Run the purge dwell every N printing layers (used with the 'every N' frequency).">N (layers)</span><span className="rv"><NumberField value={d.purge_every_n_layers} disabled={!ok} style={{ width: 56 }} onChange={(v) => setD({ purge_every_n_layers: v })} /></span></div>}
          <div className="rp-row"><span data-tip="Right before a pass, over the spittoon (the purge position): spit this many per nozzle, this many times, this far apart. Runs on the frequency above. 0 = no prime.">prime before a pass</span><span className="rv">
            <NumberField value={d.spit.spit_count} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ spit: { ...d.spit, spit_count: Math.max(0, Math.min(65535, Math.round(v))) } })} /> ×{" "}
            <select aria-label="prime repeats" value={d.spit.prime_repeats} disabled={!ok} onChange={(e) => setD({ spit: { ...d.spit, prime_repeats: Number(e.target.value) } })}>
              {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((k) => <option key={k} value={k}>{k}</option>)}
            </select>
          </span></div>
          <div className="rp-row"><span data-tip="Time between the prime's spits, and the hold after the last one, s.">prime spits apart (s)</span><span className="rv"><NumberField step="0.05" value={d.spit.spit_settle_s} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ spit: { ...d.spit, spit_settle_s: Math.max(0, Math.min(30, v)) } })} /></span></div>
          <div className="rp-row"><span data-tip="Keep-wet: while the head waits over the spittoon between layers, spit this many per nozzle every N seconds. 0 = off.">keep-wet spits</span><span className="rv"><NumberField value={d.spit.interlayer_spit_count} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ spit: { ...d.spit, interlayer_spit_count: Math.max(0, Math.min(65535, Math.round(v))) } })} /></span></div>
          <div className="rp-row"><span data-tip="How often the keep-wet spit fires while the head waits over the spittoon, s. 0 = off.">keep-wet every (s)</span><span className="rv"><NumberField step="0.5" value={d.spit.spit_interval_s} disabled={!ok} style={{ width: 64 }} onChange={(v) => setD({ spit: { ...d.spit, spit_interval_s: Math.max(0, v) } })} /></span></div>
          {!d.meteor_on && <div className="hint">Spits fire only with Meteor control on (Print › advanced › meteor).</div>}
        </div>

        <div className="rp-card">
          <h4>carbon &amp; exposure</h4>
          <div className="rp-row"><span data-tip="Target binder carbon content (weight fraction) — drives the computed IPA heater exposure.">target carbon (wt)</span><span className="rv"><NumberField step="0.01" value={d.target_carbon_wt} disabled={!ok} onChange={(v) => setD({ target_carbon_wt: v })} /></span></div>
          <div className="rp-row"><span data-tip="Part cross-sectional area (mm²) used in the heater-exposure model.">part area (mm²)</span><span className="rv"><NumberField value={d.part_area_mm2} disabled={!ok} onChange={(v) => setD({ part_area_mm2: v })} /></span></div>
          <div className="rp-row"><span data-tip="IR heater section power (W) used in the exposure model.">heater power (W)</span><span className="rv"><NumberField value={d.heater_section_power_w} disabled={!ok} onChange={(v) => setD({ heater_section_power_w: v })} /></span></div>
          <div className="rp-readout">IPA exposure — {exp ? <>energy <b>{rnd(exp.energy_j)} J</b> · dwell <b>{rnd(exp.time_s)} s</b> · sweep <b>{rnd(exp.sweep_speed_mm_s)} mm/s</b></> : "unavailable"}</div>
        </div>

        <div className="rp-card">
          <h4>finish</h4>
          <div className="rp-row"><span data-tip="FINISH drives the part cylinder to this absolute position — the spill-safe depth.">part drop-to (mm)</span><span className="rv"><NumberField value={d.part_max_mm} disabled={!ok} onChange={(v) => setD({ part_max_mm: v })} /></span></div>
          <div className="rp-note">Absolute position the part cylinder is driven to when the print finishes.</div>
        </div>
      </div>

      <details className="rp-advanced">
        <summary>advanced · per-phase speeds, machine geometry, timing</summary>
        <div className="rp-grid" style={{ marginTop: 12 }}>
          <div className="rp-card">
            <h4>precoat axis motion</h4>
            <div className="rp-note" style={{ marginTop: 0 }}>per-axis speed/accel for thin-precoat layers.</div>
            {speedRows(d.precoat_speeds, (patch) => setD({ precoat_speeds: { ...d.precoat_speeds, ...patch } }))}
          </div>
          <div className="rp-card">
            <h4>postcoat axis motion</h4>
            <div className="rp-note" style={{ marginTop: 0 }}>per-axis speed/accel for postcoat cover layers.</div>
            {speedRows(d.postcoat_speeds, (patch) => setD({ postcoat_speeds: { ...d.postcoat_speeds, ...patch } }))}
          </div>
          <div className="rp-card">
            <h4>machine geometry · positions (mm)</h4>
            <div className="rp-note" style={{ marginTop: 0 }}>absolute axis positions — set at commissioning, rarely changed per run.</div>
            {pos("feed end (top)", "feed_end_mm", "The feed piston's raised/full position.")}
            {pos("recoater home (spread)", "recoater_home_mm")}
            {pos("recoater end (far)", "recoater_end_mm", "Where the recoater parks past the feed piston before spreading.")}
            {pos("printhead home", "printhead_home_mm")}
            {pos("printhead end (jet)", "printhead_end_mm", "Far end of the printhead's jetting pass.")}
            {pos("heater home", "heater_home_mm")}
            {pos("heater end (sweep)", "heater_end_mm", "End of the heater sweep (e.g. 600).")}
          </div>
          <div className="rp-card">
            <h4>timing &amp; misc</h4>
            {pos("settle (s)", "settle_s", "Dwell after the feed-up before spreading.")}
            {pos("fast feed speed (mm/s)", "feed_fast_speed", "Speed for non-layer feed repositioning.")}
            {pos("fast feed accel (mm/s²)", "feed_fast_accel")}
            {pos("heater passes", "n_heater_passes")}
            <div className="rp-row"><span data-tip="Emit layerwise vision capture marks during the print (needs cameras).">capture stages</span><span className="rv"><Toggle checked={d.capture_stages} disabled={!ok} onChange={(v) => setD({ capture_stages: v })} /></span></div>
            <div className="rp-row"><span data-tip="Overhead science cam on the recoater: recoater ABSOLUTE position that centers it over the bed for a top-down shot. 0 = fixed camera (no capture move).">capture pose (mm)</span><span className="rv"><NumberField value={d.capture_recoater_mm} disabled={!ok} onChange={(v) => setD({ capture_recoater_mm: v })} /></span></div>
            <div className="rp-row"><span data-tip="Dwell after moving to the capture pose, before the shot, so the gantry vibration settles.">capture settle (s)</span><span className="rv"><NumberField step="0.1" value={d.capture_settle_s} disabled={!ok} onChange={(v) => setD({ capture_settle_s: v })} /></span></div>
            <div className="rp-row"><span data-tip="Standard bed, overhead camera: after each jet the build drops this far BEFORE the camera move, so the recoater never drags over the fresh green layer. The still is taken there, the recoater goes on out to the spread start, then the build seats back up to the next layer plane. 0 = off (the recoater crosses the part at the print plane).">camera clearance (mm)</span><span className="rv"><NumberField step="0.1" value={d.capture_clearance_mm} disabled={!ok} onChange={(v) => setD({ capture_clearance_mm: v })} /></span></div>
          </div>
        </div>
      </details>

      <div className="actions one tight" style={{ marginTop: 12 }}>
        <button className="cta" disabled={!ok || !dirty} onClick={save}>SET ROUTINE</button>
        <button className="cta sm" type="button" data-tip="Download these print settings as a file (to keep, share or load on another computer)." onClick={() => {
          const blob = new Blob([JSON.stringify(p.plan, null, 2)], { type: "application/json" });
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = `print_settings_${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-")}.json`;
          a.click();
          URL.revokeObjectURL(a.href);
        }}>Save settings…</button>
        <label className="cta sm" data-tip="Load a print settings file — one you saved, or the print_settings.json inside any run's zip. You'll see what changes first." style={{ cursor: ok ? "pointer" : "not-allowed", opacity: ok ? 1 : 0.5 }}>
          Load settings…
          <input type="file" accept=".json,application/json" disabled={!ok} style={{ display: "none" }} onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (!f) return;
            f.text().then((text) => {
              const r = parseSettingsFile(text);
              if (!r.ok) { window.alert(`Couldn't load ${f.name}: ${r.error}`); return; }
              const changes = planChanges(p.plan as unknown as PrintSettings, r.plan);
              if (changes.length === 0) { window.alert(`${f.name} matches the current settings.`); return; }
              const shown = changes.slice(0, 30).join("\n") + (changes.length > 30 ? `\n… and ${changes.length - 30} more` : "");
              if (!window.confirm(`Load ${f.name}? ${changes.length} setting(s) change:\n\n${shown}`)) return;
              call("load settings", () => api.setPrintSettings(r.plan as unknown as Record<string, unknown>).then((np) => { setP(np); setDraft(readDraft(np.plan)); setDirty(false); }));
            });
          }} />
        </label>
      </div>
      {!ok && <div className="lock">{gates.printActive ? "print in progress — parameters locked" : gates.connected ? "read-only · take control from the connection pill" : "connect a controller to edit"}</div>}
    </>
  );
}
