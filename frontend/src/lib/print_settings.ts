import { cleanNum } from "./format.ts";
import { flippedLayers } from "./flipped_compile.ts";
/** Mirror of backend/vention_printer_interface/control/print_settings.py: the same plan shape, the
 *  same defaults (V1.py constants) and the same step order, so the UI can preview a print_settings and
 *  show the printability verdict before asking the operator. The backend is the authority. */

export const PART = 1, FEED = 2, PRINTHEAD = 3, RECOATER = 4;
// The thick precoats now live in the priming routine (they fill the runway + part cavity with the
// build piston fixed). The print begins at the thin precoats, where the build piston first drops.
export const PHASES = ["thin_precoat", "printing", "postcoat"] as const;
// Usable build-piston travel FROM HOME with the piston ATTACHED (normal case) ~72 mm (= default
// part_max_mm). Bare actuator does ~130 mm (360 − 230), but the attached piston bottoms out ~72 mm;
// a deeper build silently under-builds. Mirrors backend print_settings.PART_USABLE_TRAVEL_MM.
export const PART_USABLE_TRAVEL_MM = 72;
export type Phase = (typeof PHASES)[number];

// Precoat-style phases lay a cover layer only (spread -> feed advance -> recoater return to 350);
// part-drop phases drop the build piston one layer (grow the part height). Mirrors the backend.
const PRECOAT_PHASES = new Set<string>(["thin_precoat", "postcoat"]);
const PART_DROP_PHASES = new Set<string>(["thin_precoat", "printing"]);
// Minimum build-piston up-seat for an imaged printing layer: mechanical slop couples piston
// direction to the print-plane position (<1 mm), so an imaged layer must end its drop moving UP
// (approach from below) — the same side the recoater/jet see — or the plane and image reference
// shift between layers. Used only as a floor when build_backlash_mm is below it. Mirrors the backend.
// The feed piston's hard floor (script FEED_HOME_POS): an advance to/below it cannot supply a layer.
const FEED_FLOOR_MM = 0;

export interface PhasePlan {
  layer_thickness_mm: number;
  feed_thickness_mm: number;
  n_layers: number;
  part_speed: number;
  part_accel: number;
  feed_speed: number;
  feed_accel: number;
  printhead_speed: number;
  printhead_accel: number;
  recoater_speed: number;
  recoater_accel: number;
}

export interface PrintSettings {
  thin_precoat: PhasePlan;
  printing: PhasePlan;
  postcoat: PhasePlan;
  n_jet_passes: number;
  pre_heater_drop_mm: number;
  postcoat_enabled: boolean;
  feed_end_mm: number;
  recoater_home_mm: number;
  recoater_return_mm: number;
  recoater_end_mm: number;
  heater_home_mm: number;
  heater_start_mm: number;
  heater_end_mm: number;
  printhead_home_mm: number;
  printhead_end_mm: number;
  printhead_multipass_return_mm: number;
  printhead_start_mm: number;
  purge_dwell_s: number;
  purge_mode: string; // "every_pass" | "per_layer" | "every_n_layers"
  purge_every_n_layers: number;
  purge_position_mm: number | null;
  // Meteor Remote API control (OFF by default; mirrors the backend). The purge position is the spittoon.
  meteor_control: boolean;
  // Paper mode: only the printhead gantry moves, printing layers only, no primed bed (mirrors the backend).
  paper_mode?: boolean;
  // Return-pass jetting (mirrors the backend): even passes jet OUT, odd passes jet BACK; the job starts
  // bidirectional. The reverse page is triggered by a software PD at the far end, or not at all.
  return_pass_jetting?: boolean;
  return_pass_trigger?: string; // "force_pd_far" | "none"
  meteor_trigger: string; // "external" | "force_pd"
  pd_park_mm: number | null; // force_pd: where the printhead parks for every software PD (null = printhead start)
  spit_count: number; // fires per nozzle at each purge window; 0 = no spit
  spit_settle_s: number;
  spit_interval_s: number; // keep-wet spits between layers: every this many s while waiting (0 = off)
  prime_repeats: number; // prime before a pass: spit_count, this many times, spit_settle_s apart
  interlayer_spit_count: number; // keep-wet spit size between layers
  maintenance_position_mm: number; // nozzle maintenance during a print: the printhead parks here
  meteor_confirm_timeout_s: number;
  part_max_mm: number;
  build_piston_max_mm: number; // per-cylinder usable max travel from home (operator-set)
  feed_piston_max_mm: number;
  heater_speed: number;
  heater_accel: number;
  n_heater_passes: number;
  heater_enabled: boolean;
  settle_s: number;
  feed_backlash_mm: number;
  feed_clear_mm: number; // drop the feed this much after the spread, before the printhead passes
  jet_trails_spread: boolean; // overlap: the jet starts while the recoater returns (skips feed clear)
  build_backlash_mm: number; // build-piston anti-backlash: overshoot the drop, return to target
  absolute_layer_seat: boolean; // opt-in: position the build piston by ABSOLUTE seat (no drift); false = relative
  feed_fast_speed: number;
  feed_fast_accel: number;
  capture_stages: boolean; // emit layerwise vision capture marks (OFF by default; no cameras yet)
  capture_stages_enabled: string[]; // which stages to capture when capture_stages is on (subset of CAPTURE_STAGES)
  capture_recoater_mm: number; // overhead science cam: recoater pose to center it over the bed (0 = fixed cam)
  capture_settle_s: number; // dwell after moving to the capture pose before the shot
  capture_clearance_mm: number; // build drop after jetting so the camera move never drags the green part (0 = off)
  // Bed layout (spec 2026-12-14-flipped-bed-design.md): "flipped" = motor 2 (left) builds, motor 1
  // feeds, spread right -> left, jet only over the left cylinder. flip_* are measured by jogging.
  bed_layout: string;
  flip_spread_start_mm: number | null;
  flip_spread_end_mm: number | null;
  flip_capture_mm: number | null;
  flip_printhead_end_mm: number | null;
  flip_heater_start_mm: number | null;
  flip_heater_end_mm: number | null;
  flip_reseat_before_jet: boolean;
}

/** (build_axis, feed_axis): standard [1, 2]; flipped [2, 1] — the left cylinder builds. */
export function roles(p: Pick<PrintSettings, "bed_layout">): [number, number] {
  return p.bed_layout === "flipped" ? [FEED, PART] : [PART, FEED];
}
/** Recoater hard cap requested for camera moves; the operator clamps it to its limit. */
export const CAMERA_TRAVEL_SPEED = 400;

/** The three per-layer capture stages, in the canonical order the backend emits them. */
export const CAPTURE_STAGES = ["pre_jet", "post_jet", "post_heat"] as const;
export const CAPTURE_STAGE_LABEL: Record<string, string> = {
  pre_jet: "pre-jet", post_jet: "post-jet", post_heat: "post-heat",
};

/** True when the slicer declared a multipass factor (#7) that the print is NOT currently set to —
 *  drives the "created with multipass Nx" warning. A missing/invalid slicer value never warns
 *  (data-contract: absence is not a mismatch). Pure. */
export function multipassMismatch(slicer: number | null | undefined, currentPasses: number): boolean {
  return slicer != null && slicer >= 1 && currentPasses !== slicer;
}

/** Toggle one stage in the enabled list, always returning the valid stages in canonical order.
 *  Pure so it can be unit-tested; the backend re-canonicalizes untrusted input regardless. */
export function toggleCaptureStage(enabled: readonly string[], stage: string): string[] {
  const has = enabled.includes(stage);
  const next = new Set(enabled.filter((s) => (CAPTURE_STAGES as readonly string[]).includes(s)));
  if (has) next.delete(stage); else if ((CAPTURE_STAGES as readonly string[]).includes(stage)) next.add(stage);
  return CAPTURE_STAGES.filter((s) => next.has(s));
}

const basePhase: PhasePlan = {
  layer_thickness_mm: 2, feed_thickness_mm: 2, n_layers: 1, part_speed: 2.5, part_accel: 15,
  feed_speed: 2.5, feed_accel: 15, printhead_speed: 100, printhead_accel: 500,
  recoater_speed: 100, recoater_accel: 500,
};

export const DEFAULT_PLAN: PrintSettings = {
  thin_precoat: { ...basePhase, layer_thickness_mm: 0.2, feed_thickness_mm: 0.4, n_layers: 2 },
  printing: { ...basePhase, layer_thickness_mm: 2, feed_thickness_mm: 0.4, n_layers: 10 },
  postcoat: { ...basePhase, layer_thickness_mm: 5, feed_thickness_mm: 0, n_layers: 1 },
  n_jet_passes: 1, pre_heater_drop_mm: 0, postcoat_enabled: true,
  feed_end_mm: 145, recoater_home_mm: 5, recoater_return_mm: 350, recoater_end_mm: 950,
  heater_home_mm: 5, heater_start_mm: 425, heater_end_mm: 600,
  printhead_home_mm: 5, printhead_end_mm: 900, printhead_multipass_return_mm: 250, printhead_start_mm: 250, part_max_mm: 72, build_piston_max_mm: 72, feed_piston_max_mm: 72,
  purge_dwell_s: 0, purge_mode: "per_layer", purge_every_n_layers: 5, purge_position_mm: null,
  meteor_control: false, paper_mode: false, return_pass_jetting: false, return_pass_trigger: "force_pd_far", meteor_trigger: "external", pd_park_mm: null, spit_count: 1500, spit_settle_s: 0.2, spit_interval_s: 2.5, prime_repeats: 1, interlayer_spit_count: 1500, maintenance_position_mm: 250, meteor_confirm_timeout_s: 30,
  heater_speed: 50, heater_accel: 250, n_heater_passes: 1,
  heater_enabled: false, settle_s: 1, feed_backlash_mm: 0, feed_clear_mm: 0.5, jet_trails_spread: false, build_backlash_mm: 0, absolute_layer_seat: false, feed_fast_speed: 5, feed_fast_accel: 30,
  capture_stages: false, capture_stages_enabled: ["pre_jet", "post_jet", "post_heat"],
  capture_recoater_mm: 0, capture_settle_s: 0.5, capture_clearance_mm: 1,
  bed_layout: "standard", flip_spread_start_mm: null, flip_spread_end_mm: null, flip_capture_mm: null,
  flip_printhead_end_mm: null, flip_heater_start_mm: null, flip_heater_end_mm: null, flip_reseat_before_jet: false,
};

export type StepKind = "hold" | "home" | "set_speed" | "set_accel" | "move_abs" | "move_rel" | "seat_part" | "wait" | "dwell" | "await_capture" | "heater" | "mark"
  | "meteor_arm" | "meteor_spit" | "meteor_trigger" | "meteor_confirm" | "meteor_end";
export const METEOR_TRIGGERS = ["external", "force_pd"] as const;

/** Where the printhead parks for a software product detect (backend pd_park_position). */
export function pdParkPosition(p: PrintSettings): number {
  return p.pd_park_mm ?? p.printhead_start_mm;
}

/** When the automatic prep spit fires, in words (it rides the purge schedule; needs Meteor control). */
export function spitScheduleLabel(p: PrintSettings): string {
  if (!p.meteor_control) return "off — needs Meteor control";
  if (p.spit_count <= 0) return "off";
  if (p.purge_mode === "every_pass") return "before each jet pass";
  if (p.purge_mode === "every_n_layers") return `before every ${Math.max(p.purge_every_n_layers, 1)}th layer`;
  return "before each layer";
}

/** Where the purge/spit window holds the printhead (backend purge_position): the spittoon. */
/** Where the head waits after a layer's last pass: over the spittoon when it spits between layers
 *  (mirrors backend printhead_rest), else home. */
export function printheadRest(p: PrintSettings): number {
  return p.meteor_control && (p.interlayer_spit_count ?? 0) > 0 && (p.spit_interval_s ?? 0) > 0 ? purgePosition(p) : p.printhead_home_mm;
}

export function purgePosition(p: PrintSettings): number {
  // Matt 2026-12-21: the head never reaches 0 mm mid-print; nothing below home is the spittoon. Mirrors backend.
  return p.purge_position_mm === null || p.purge_position_mm === undefined ? p.printhead_start_mm : Math.max(p.purge_position_mm, p.printhead_home_mm);
}

/** Longest the print holds at the capture pose for one still (backend control/capture_gate.py). */
export const CAPTURE_TIMEOUT_S = 10;
export interface Step {
  index: number;
  phase: string;
  layer: number;
  kind: StepKind;
  axis: number | null;
  value: number | null;
  label: string;
  part_height_mm: number;
}

const counts = (p: PrintSettings, ph: Phase): boolean => ph !== "postcoat" || p.postcoat_enabled;
export function totalThickness(p: PrintSettings): number {
  return PHASES.reduce((s, ph) => (counts(p, ph) ? s + p[ph].layer_thickness_mm * p[ph].n_layers : s), 0);
}
export function totalLayers(p: PrintSettings): number {
  if (p.paper_mode) return p.printing.n_layers; // paper mode runs only the printing layers
  return PHASES.reduce((s, ph) => (counts(p, ph) ? s + p[ph].n_layers : s), 0);
}

/** Same reasons as PrintSettings.validate() (travel window defaults to the axis extents). */
export function validate(p: PrintSettings, travelMax: Record<number, number> = { 2: 145, 3: 970, 4: 972 }): string[] {
  const reasons: string[] = [];
  const total = totalThickness(p);
  if (total > p.feed_end_mm)
    reasons.push(`total thickness ${total.toFixed(1)} mm exceeds feed travel ${p.feed_end_mm.toFixed(1)} mm (V1.py printability check)`);
  const deepestPart = Math.max(total, p.part_max_mm);
  // Piston max fields are per MOTOR (build_piston_max_mm = motor 1); flipping swaps the roles.
  const buildMax = p.bed_layout === "flipped" ? p.feed_piston_max_mm : p.build_piston_max_mm;
  if (deepestPart > buildMax)
    reasons.push(`build reaches ${deepestPart.toFixed(1)} mm but the build piston's max travel is ${buildMax.toFixed(1)} mm from home — it stops there, so the part would not finish (silent under-build)`);
  for (const ph of PHASES) if (p[ph].n_layers > 0 && p[ph].layer_thickness_mm <= 0) reasons.push(`${ph}.layer_thickness_mm must be > 0 when n_layers > 0`);
  const positions: Array<[string, number, number]> = [
    ["feed_end_mm", FEED, p.feed_end_mm], ["recoater_home_mm", RECOATER, p.recoater_home_mm],
    ["recoater_end_mm", RECOATER, p.recoater_end_mm], ["heater_home_mm", RECOATER, p.heater_home_mm],
    ["heater_end_mm", RECOATER, p.heater_end_mm], ["printhead_home_mm", PRINTHEAD, p.printhead_home_mm],
    ["printhead_end_mm", PRINTHEAD, p.printhead_end_mm],
  ];
  for (const [label, axis, v] of positions) {
    const hi = travelMax[axis] ?? Infinity;
    if (v < 0 || v > hi) reasons.push(`${label}=${v} outside axis ${axis} travel [0, ${hi}]`);
  }
  if (totalLayers(p) === 0) reasons.push("no layers to print");
  if (p.meteor_control && !(METEOR_TRIGGERS as readonly string[]).includes(p.meteor_trigger))
    reasons.push(`meteor_trigger must be one of ${METEOR_TRIGGERS.join(", ")}`);
  if (p.return_pass_jetting) {
    if (!p.meteor_control) reasons.push("jetting on the return pass needs Meteor control");
    if (p.n_jet_passes < 2 || p.n_jet_passes % 2) reasons.push("jetting on the return pass needs an even number of jet passes (page 1 out, page 2 back)");
  }
  let jetEnd = p.printhead_end_mm;
  if (p.bed_layout === "flipped") {
    const need = (p.paper_mode ? ["flip_printhead_end_mm"] // only the printhead moves on paper
      : ["flip_spread_start_mm", "flip_spread_end_mm", "flip_capture_mm", "flip_printhead_end_mm"]
        .concat(p.heater_enabled ? ["flip_heater_start_mm", "flip_heater_end_mm"] : [])) as (keyof PrintSettings)[];
    const missing = need.filter((f) => p[f] == null);
    if (missing.length) reasons.push(`flipped bed: measure these positions first (jog the axis, then set it): ${missing.join(", ")}`);
    if (p.flip_printhead_end_mm != null) {
      jetEnd = p.flip_printhead_end_mm;
      if (p.n_jet_passes > 1 && p.printhead_multipass_return_mm >= jetEnd)
        reasons.push(`flipped bed: the multipass return (${p.printhead_multipass_return_mm} mm) must be before the flipped jet end (flip_printhead_end_mm ${jetEnd})`);
    }
  }
  if (p.meteor_control && p.meteor_trigger === "force_pd" && pdParkPosition(p) >= jetEnd)
    reasons.push(`the software-PD park (${pdParkPosition(p)} mm) must be before the end of the jet pass (${jetEnd} mm): the image is counted from there`);
  return reasons;
}

/** Exact mirror of compile_print(): the faithful async-lab-script step sequence (fidelity spec).
 *  Primed start homes the two gantries only; per printing layer the recoater retract and printhead
 *  jet run concurrently under ONE wait; precoat-style phases return the recoater to 350; the finish
 *  homes the gantries then drives the part to part_max; feed exhaustion is a terminal safety stop. */
type AddStep = (phase: string, layer: number, kind: StepKind, axis?: number | null, value?: number | null, label?: string) => void;

/** One printing layer's jet passes (backend _jet_passes): per pass the purge/spit window by the
 *  purge schedule, then (Meteor control) trigger → jet to printhead_end_mm → confirm → return. */
function jetPasses(add: AddStep, plan: PrintSettings, name: string, layerNo: number, printLayer: number): void {
  // Nozzle-purge schedule: every pass, once per layer, or every N printing layers.
  const spitOn = plan.meteor_control && plan.spit_count > 0;
  const purgeOn = plan.purge_dwell_s > 0 || spitOn;
  const purgeEveryPass = purgeOn && plan.purge_mode === "every_pass";
  const purgeFirstPass = purgeOn && (plan.purge_mode === "per_layer"
    || (plan.purge_mode === "every_n_layers"
        && (printLayer - 1) % Math.max(plan.purge_every_n_layers, 1) === 0));
  if (plan.return_pass_jetting && plan.meteor_control) {
    // Return-pass jetting (backend _jet_passes_there_and_back): even passes OUT, odd passes BACK.
    const force = plan.meteor_trigger === "force_pd";
    const backTo = force ? pdParkPosition(plan) : plan.printhead_start_mm;
    for (let j = 0; j < plan.n_jet_passes; j++) {
      if (j % 2 === 0) {
        if (purgeEveryPass || (purgeFirstPass && j === 0)) {
          add(name, layerNo, "move_abs", PRINTHEAD, purgePosition(plan));
          add(name, layerNo, "wait");
          if (spitOn) {
            for (let r = 0; r < Math.max(1, plan.prime_repeats ?? 1); r++) {
              add(name, layerNo, "meteor_spit", PRINTHEAD, plan.spit_count, "spit");
              if (plan.spit_settle_s > 0) add(name, layerNo, "dwell", null, plan.spit_settle_s, "spit settle");
            }
          }
          if (plan.purge_dwell_s > 0) add(name, layerNo, "dwell", null, plan.purge_dwell_s, "nozzle purge");
        }
        if (force) {
          add(name, layerNo, "move_abs", PRINTHEAD, pdParkPosition(plan), "PD park");
          add(name, layerNo, "wait");
          add(name, layerNo, "meteor_trigger", PRINTHEAD, pdParkPosition(plan), "trigger page");
        } else add(name, layerNo, "meteor_trigger", null, null, "trigger page");
        add(name, layerNo, "move_abs", PRINTHEAD, plan.printhead_end_mm);
        add(name, layerNo, "wait");
      } else {
        if ((plan.return_pass_trigger ?? "force_pd_far") === "force_pd_far") add(name, layerNo, "meteor_trigger", PRINTHEAD, plan.printhead_end_mm, "return trigger");
        add(name, layerNo, "move_abs", PRINTHEAD, backTo, "return jet");
        add(name, layerNo, "wait");
      }
      add(name, layerNo, "meteor_confirm", null, plan.meteor_confirm_timeout_s, "confirm page printed");
    }
    add(name, layerNo, "move_abs", PRINTHEAD, printheadRest(plan));
    add(name, layerNo, "wait");
    return;
  }
  // Multipass shuttles the printhead back only to printhead_multipass_return_mm between passes
  // (saves travel), and home on the LAST pass to clear the next recoat.
  for (let j = 0; j < plan.n_jet_passes; j++) {
    if (purgeEveryPass || (purgeFirstPass && j === 0)) {
      add(name, layerNo, "move_abs", PRINTHEAD, purgePosition(plan));
      add(name, layerNo, "wait");
      if (spitOn) {
        // position-gated spit over the spittoon (the backend re-checks the head position)
        for (let r = 0; r < Math.max(1, plan.prime_repeats ?? 1); r++) {
          add(name, layerNo, "meteor_spit", PRINTHEAD, plan.spit_count, "spit");
          if (plan.spit_settle_s > 0) add(name, layerNo, "dwell", null, plan.spit_settle_s, "spit settle");
        }
      }
      if (plan.purge_dwell_s > 0) add(name, layerNo, "dwell", null, plan.purge_dwell_s, "nozzle purge");
    }
    if (plan.meteor_control) {
      if (plan.meteor_trigger === "force_pd") {
        // software PD: park at ONE known position every pass (the executor checks it's there)
        add(name, layerNo, "move_abs", PRINTHEAD, pdParkPosition(plan), "PD park");
        add(name, layerNo, "wait");
        add(name, layerNo, "meteor_trigger", PRINTHEAD, pdParkPosition(plan), "trigger page");
      } else add(name, layerNo, "meteor_trigger", null, null, "trigger page");
    }
    add(name, layerNo, "move_abs", PRINTHEAD, plan.printhead_end_mm);
    add(name, layerNo, "wait");
    if (plan.meteor_control) add(name, layerNo, "meteor_confirm", null, plan.meteor_confirm_timeout_s, "confirm page printed");
    const last = j === plan.n_jet_passes - 1;
    add(name, layerNo, "move_abs", PRINTHEAD, last ? printheadRest(plan) : plan.printhead_multipass_return_mm);
    add(name, layerNo, "wait");
  }
}

/** Paper mode (backend _compile_paper): home the printhead, (Meteor) queue the job, run each
 *  PRINTING layer's jet passes, then stop the job and home the printhead. Nothing else moves. */
function compilePaper(plan: PrintSettings): Step[] {
  const out: Step[] = [];
  const add: AddStep = (phase, layer, kind, axis = null, value = null, label = "") =>
    out.push({ index: out.length, phase, layer, kind, axis, value, label, part_height_mm: 0 });
  const ph = plan.printing;
  add("setup", 0, "home", PRINTHEAD);
  add("setup", 0, "wait");
  add("setup", 0, "set_speed", PRINTHEAD, ph.printhead_speed);
  add("setup", 0, "set_accel", PRINTHEAD, ph.printhead_accel);
  if (plan.meteor_control) add("setup", 0, "meteor_arm", null, null, "queue job on Meteor");
  for (let i = 1; i <= ph.n_layers; i++) {
    add("printing", i, "mark", null, null, "layer_start");
    jetPasses(add, plan, "printing", i, i);
    add("printing", i, "mark", null, null, "layer_end");
  }
  if (plan.meteor_control) add("finish", ph.n_layers, "meteor_end", null, null, "stop + clear Meteor job");
  add("finish", ph.n_layers, "home", PRINTHEAD);
  add("finish", ph.n_layers, "wait");
  return out;
}

export function compilePrint(plan: PrintSettings): Step[] {
  if (plan.paper_mode) {
    return compilePaper(plan.bed_layout === "flipped" && plan.flip_printhead_end_mm != null
      ? { ...plan, printhead_end_mm: plan.flip_printhead_end_mm } : plan);
  }
  const out: Step[] = [];
  let height = 0;
  const add = (phase: string, layer: number, kind: StepKind, axis: number | null = null, value: number | null = null, label = "") =>
    out.push({ index: out.length, phase, layer, kind, axis, value, label, part_height_mm: height });

  // SETUP (primed start): home GANTRIES ONLY, then an initial safe profile for all four axes.
  add("setup", 0, "home", PRINTHEAD);
  add("setup", 0, "wait");
  add("setup", 0, "home", RECOATER);
  add("setup", 0, "wait");
  const base = plan.thin_precoat; // a representative base profile for all four axes
  const [buildAxis, feedAxis] = roles(plan);
  add("setup", 0, "set_speed", buildAxis, base.part_speed);
  add("setup", 0, "set_accel", buildAxis, base.part_accel);
  add("setup", 0, "set_speed", feedAxis, base.feed_speed);
  add("setup", 0, "set_accel", feedAxis, base.feed_accel);
  add("setup", 0, "set_speed", RECOATER, base.recoater_speed);
  add("setup", 0, "set_accel", RECOATER, base.recoater_accel);
  add("setup", 0, "set_speed", PRINTHEAD, base.printhead_speed);
  add("setup", 0, "set_accel", PRINTHEAD, base.printhead_accel);
  // No printhead park: after homing it stays home (5). Parking it mid-bed (250) would sit it right
  // in the recoater's spread path and block coating. The pistons stay at the primed bed.
  if (plan.meteor_control) add("setup", 0, "meteor_arm", null, null, "queue job on Meteor");
  if (plan.bed_layout === "flipped") return flippedLayers(out, plan, (h) => { height = h; }, add, jetPasses);

  let feedPos = plan.feed_end_mm; // running feed column top; drops by each feed advance
  let layerNo = 0;
  let printLayer = 0; // 1-based printing-layer index (for the nozzle-purge schedule)
  let exhausted = false;
  let feedLowered = 0; // feed_clear_mm drops not yet recovered by a feed-up
  let cleared = 0; // how far the part still sits below its plane after a camera-clearance drop
  for (const name of PHASES) {
    if (name === "postcoat" && !plan.postcoat_enabled) continue;
    const ph = plan[name];
    if (ph.n_layers === 0) continue;
    // Per-phase speeds/accels for all four axes (order: PART, FEED, PRINTHEAD, RECOATER).
    add(name, layerNo, "set_speed", PART, ph.part_speed);
    add(name, layerNo, "set_accel", PART, ph.part_accel);
    add(name, layerNo, "set_speed", FEED, ph.feed_speed);
    add(name, layerNo, "set_accel", FEED, ph.feed_accel);
    add(name, layerNo, "set_speed", PRINTHEAD, ph.printhead_speed);
    add(name, layerNo, "set_accel", PRINTHEAD, ph.printhead_accel);
    add(name, layerNo, "set_speed", RECOATER, ph.recoater_speed);
    add(name, layerNo, "set_accel", RECOATER, ph.recoater_accel);
    for (let idx = 0; idx < ph.n_layers; idx++) {
      // Feed running dry: pause for a refill (the feed holds feed_piston_max_mm at most); stop only
      // when even a full feed can't supply one layer. Mirrors backend compile_print.
      if (ph.feed_thickness_mm > 0 && feedPos - ph.feed_thickness_mm <= FEED_FLOOR_MM) {
        add(name, layerNo + 1, "move_abs", RECOATER, plan.recoater_home_mm);
        add(name, layerNo + 1, "wait");
        if (plan.feed_piston_max_mm - ph.feed_thickness_mm <= FEED_FLOOR_MM) {
          add(name, layerNo + 1, "mark", null, null, "feed_exhausted");
          exhausted = true;
          break;
        }
        add(name, layerNo + 1, "move_abs", FEED, plan.feed_piston_max_mm, "lower feed for refill");
        add(name, layerNo + 1, "wait");
        add(name, layerNo + 1, "hold", null, null, "Feed refill: fill the feed with powder to flush, level it, then Resume");
        feedPos = plan.feed_piston_max_mm;
        feedLowered = 0; // the absolute move replaced any clearance drop
      }
      if (name === "printing" && printLayer === 0 && plan.capture_stages
          && plan.capture_stages_enabled.includes("post_jet") && plan.capture_recoater_mm > 0) {
        // Matt 2026-12-16: a still of the precoated bed before printed layer 1's drop and recoat
        // (layers 2+ get theirs from the previous post-jet still). Mirrors backend compile_print.
        add(name, layerNo, "move_abs", RECOATER, plan.capture_recoater_mm);
        add(name, layerNo, "wait");
        if (plan.capture_settle_s > 0) add(name, layerNo, "dwell", null, plan.capture_settle_s, "camera settle");
        add(name, layerNo, "mark", null, null, "capture:post_jet");
        add(name, layerNo, "await_capture", null, CAPTURE_TIMEOUT_S, "wait for science still");
      }
      layerNo++;
      if (PART_DROP_PHASES.has(name)) height += ph.layer_thickness_mm;

      add(name, layerNo, "mark", null, null, "layer_start");
      // 1) PART DROP — thin_precoat & printing only (postcoat holds the part fixed). V1.py drops the
      // build piston FIRST, before the recoater repositions or the feed supplies powder.
      // Anti-backlash: overshoot the drop DOWN by build_backlash_mm, then return UP to the target
      // (net descent = layer_thickness), so the drop is approached one-sided. Mirrors the backend.
      const preload = ph.feed_thickness_mm > 0 ? plan.feed_backlash_mm : 0;
      const dropPart = (already: number) => {
        // Downstroke only by default (Matt 2026-12-12: the plane repeats while the piston never
        // reverses). build_backlash_mm > 0 is the opt-in up-return. ``already`` = a camera
        // clearance the part still sits at, so the relative move nets one layer. Mirrors the backend.
        const seat = plan.build_backlash_mm;
        if (plan.absolute_layer_seat) {
          // ABSOLUTE: seat_part carries the cumulative commanded height; the controller moves to
          // (primed datum + height). Overshoot to height+seat (down), return to height (up). Mirrors backend.
          add(name, layerNo, "seat_part", PART, height + seat);
          add(name, layerNo, "wait");
          add(name, layerNo, "seat_part", PART, height, "build seat");
          add(name, layerNo, "wait");
        } else {
          add(name, layerNo, "move_rel", PART, ph.layer_thickness_mm + seat - already);
          add(name, layerNo, "wait");
          if (seat > 0) {
            add(name, layerNo, "move_rel", PART, -seat, "build backlash return");
            add(name, layerNo, "wait");
          }
        }
      };
      // 2) REPOSITION — recoater past the feed piston out to the far end, so it can spread on the way
      // back. Optional anti-backlash: drop the feed a little BEFORE this move (keeps the nozzles clear
      // of powder, and lets the feed-up below approach from below, taking up mechanical slop).
      const reposition = () => {
        if (preload > 0) {
          add(name, layerNo, "move_rel", FEED, preload, "feed backlash preload down");
          add(name, layerNo, "wait");
        }
        add(name, layerNo, "move_abs", RECOATER, plan.recoater_end_mm);
        add(name, layerNo, "wait");
      };
      if (cleared > 0) {
        // The last layer's part still sits below its plane (camera clearance): recoater out to the
        // spread start over it FIRST, then seat up to this layer's plane. Mirrors the backend.
        reposition();
        if (PART_DROP_PHASES.has(name)) dropPart(cleared);
        else if (plan.absolute_layer_seat) { add(name, layerNo, "seat_part", PART, height, "seat up after camera"); add(name, layerNo, "wait"); }
        else { add(name, layerNo, "move_rel", PART, -cleared, "seat up after camera"); add(name, layerNo, "wait"); }
        cleared = 0;
      } else {
        if (PART_DROP_PHASES.has(name)) dropPart(0);
        reposition();
      }

      // 3) FEED ADVANCE — every phase incl. printing (the feed piston is the powder supply).
      // Net advance stays feed_thickness; the up move also undoes the preload drop.
      if (ph.feed_thickness_mm > 0) {
        add(name, layerNo, "move_rel", FEED, -(ph.feed_thickness_mm + preload + feedLowered), "feed up");
        feedLowered = 0;
        add(name, layerNo, "wait");
        add(name, layerNo, "dwell", null, plan.settle_s);
        feedPos -= ph.feed_thickness_mm;
      }

      // 4) PRECOAT RETURN vs PRINT.
      if (PRECOAT_PHASES.has(name)) {
        add(name, layerNo, "move_abs", RECOATER, plan.recoater_return_mm);
        add(name, layerNo, "wait");
        add(name, layerNo, "mark", null, null, "layer_end");
        continue;
      }

      // ---- printing ----
      printLayer += 1;
      const capStages = plan.capture_stages ? plan.capture_stages_enabled : [];
      const addCapture = (stage: string) => {
        if (plan.capture_recoater_mm > 0) {
          add(name, layerNo, "move_abs", RECOATER, plan.capture_recoater_mm);
          add(name, layerNo, "wait");
          if (plan.capture_settle_s > 0) add(name, layerNo, "dwell", null, plan.capture_settle_s, "camera settle");
        }
        add(name, layerNo, "mark", null, null, `capture:${stage}`);
        // then hold until the operator has STORED the still (or the timeout) — mirrors the backend
        add(name, layerNo, "await_capture", null, CAPTURE_TIMEOUT_S, "wait for science still");
      };
      if (capStages.includes("pre_jet")) addCapture("pre_jet");
      // Concurrent jet + retract: recoater home WHILE the printhead jets; ONE wait covers both.
      add(name, layerNo, "move_abs", RECOATER, plan.recoater_home_mm);
      if (plan.feed_clear_mm > 0 && !plan.jet_trails_spread) { // spread done, feed dropped, THEN the printhead passes
        add(name, layerNo, "wait");
        add(name, layerNo, "move_rel", FEED, plan.feed_clear_mm, "feed clear of printhead");
        add(name, layerNo, "wait");
        feedLowered += plan.feed_clear_mm;
      }
      jetPasses(add, plan, name, layerNo, printLayer);
      if (plan.capture_clearance_mm > 0 && plan.capture_recoater_mm > 0
          && (capStages.includes("post_jet") || capStages.includes("post_heat"))) {
        // Matt 2026-12-21: drop clear of the fresh layer before the camera move. Mirrors the backend.
        add(name, layerNo, "move_rel", PART, plan.capture_clearance_mm, "camera clearance");
        add(name, layerNo, "wait");
        cleared = plan.capture_clearance_mm;
      }
      if (capStages.includes("post_jet")) addCapture("post_jet");
      if (plan.pre_heater_drop_mm > 0) {
        add(name, layerNo, "move_rel", PART, plan.pre_heater_drop_mm, "pre-heater drop");
        add(name, layerNo, "wait");
        if (cleared > 0) cleared += plan.pre_heater_drop_mm;
      }
      if (plan.heater_enabled) {
        // Heater sweep 425 -> 600 with a slow-follow recoater profile, then restore.
        add(name, layerNo, "move_abs", RECOATER, plan.heater_start_mm);
        add(name, layerNo, "wait");
        add(name, layerNo, "heater", null, 1);
        add(name, layerNo, "set_speed", RECOATER, plan.heater_speed);
        add(name, layerNo, "set_accel", RECOATER, plan.heater_accel);
        add(name, layerNo, "move_abs", RECOATER, plan.heater_end_mm);
        add(name, layerNo, "wait");
        add(name, layerNo, "heater", null, 0);
        add(name, layerNo, "set_speed", RECOATER, ph.recoater_speed);
        add(name, layerNo, "set_accel", RECOATER, ph.recoater_accel);
      }
      if (cleared > 0) {
        // stays dropped: the next layer seats up once the recoater is out at 950
      } else if (plan.absolute_layer_seat && PART_DROP_PHASES.has(name) && plan.pre_heater_drop_mm > 0) {
        // Absolute re-seat to the layer plane after the clearance drop/heat (from below). Mirrors backend.
        add(name, layerNo, "seat_part", PART, height, "raise to layer (re-seat)");
        add(name, layerNo, "wait");
      } else if (plan.pre_heater_drop_mm > 0) {
        add(name, layerNo, "move_rel", PART, -plan.pre_heater_drop_mm, "raise to layer");
        add(name, layerNo, "wait");
      }
      if (capStages.includes("post_heat")) addCapture("post_heat");
      // NO end-of-layer recoater reposition. The recoater stays where the spread (home) or the heater
      // sweep (600) left it and moves out to the spread start (950) only at the NEXT layer's start,
      // AFTER that layer's feed preload. Parking it at 950 here made the next preload land too late.
      add(name, layerNo, "mark", null, null, "layer_end");
    }
    if (exhausted) break;
  }

  if (exhausted) { // terminal stop: recoater parked home, fault marked, no part->max
    if (plan.meteor_control) add("finish", layerNo, "meteor_end", null, null, "stop + clear Meteor job");
    return out;
  }

  // FINISH: home the gantries, then drive the part cylinder to its max travel.
  if (plan.meteor_control) add("finish", layerNo, "meteor_end", null, null, "stop + clear Meteor job");
  add("finish", layerNo, "home", PRINTHEAD);
  add("finish", layerNo, "wait");
  add("finish", layerNo, "home", RECOATER);
  add("finish", layerNo, "wait");
  add("finish", layerNo, "move_abs", PART, plan.part_max_mm);
  add("finish", layerNo, "wait");
  return out;
}

/** Human label for a step, for the print_settings cursor. */
const n = (v: number | null | undefined): string => (typeof v === "number" ? cleanNum(v, 3) : "—");

export function describeStep(s: Step | null | undefined): string {
  if (!s) return "—";
  const ax = s.axis ? ({ 1: "build", 2: "feed", 3: "printhead", 4: "recoater" } as Record<number, string>)[s.axis] : "";
  switch (s.kind) {
    case "home": return ax ? `home ${ax}` : "home";
    // Compiled values accumulate float error (abs seat heights sum layer thicknesses): cleanNum.
    case "set_speed": return `${ax} speed ${n(s.value)} mm/s`;
    case "set_accel": return `${ax} accel ${n(s.value)} mm/s²`;
    case "move_abs": return `${ax} → ${n(s.value)} mm`;
    case "move_rel": return `${ax} ${s.value! >= 0 ? "+" : ""}${n(s.value)} mm`;
    case "seat_part": return `${ax} seat → ${n(s.value)} mm (abs)`;
    case "wait": return "wait for motion";
    case "dwell": return `dwell ${n(s.value)}s`;
    case "hold": return s.label || "pause — Resume to continue";
    case "await_capture": return `wait for science still (≤ ${n(s.value)}s)`;
    case "heater": return s.value ? "heater ON" : "heater off";
    case "meteor_arm": return "Meteor: queue job + start";
    case "meteor_spit": return `Meteor: spit ×${n(s.value)} (over spittoon)`;
    case "meteor_trigger": return `Meteor: trigger layer ${s.layer} page`;
    case "meteor_confirm": return `Meteor: confirm page printed (≤ ${n(s.value)}s)`;
    case "meteor_end": return "Meteor: stop + clear job";
    case "mark": return s.label === "layer_start" ? `layer ${s.layer} start` : s.label === "feed_exhausted" ? "feed exhausted — stopped" : `layer ${s.layer} done`;
  }
}

/** Minimum feed : drop ratio before the Print page warns. At 1:1 any powder the blade carries past
 *  the cylinder short-shots the build (2026-12-14: 0.4 mm feed per 0.4 mm precoat drop left layers
 *  1-2 short until the 4x printing layers caught up at layer 5-6). */
export const MIN_FEED_RATIO = 2;

/** One warning per phase that drops the build piston but feeds less than MIN_FEED_RATIO x its drop. */
export function feedRatioWarnings(p: PrintSettings): string[] {
  if (p.paper_mode) return [];
  const names: Record<string, string> = { thin_precoat: "thin precoat", printing: "printing" };
  const out: string[] = [];
  for (const ph of PHASES) {
    const s = p[ph];
    if (!PART_DROP_PHASES.has(ph) || s.n_layers <= 0 || s.layer_thickness_mm <= 0) continue;
    const ratio = s.feed_thickness_mm / s.layer_thickness_mm;
    if (ratio >= MIN_FEED_RATIO) continue;
    const want = cleanNum(MIN_FEED_RATIO * s.layer_thickness_mm);
    out.push(`${names[ph]} feeds ${cleanNum(s.feed_thickness_mm)} mm per ${cleanNum(s.layer_thickness_mm)} mm drop (${cleanNum(Math.round(ratio * 10) / 10)}x) — the build will short-shot; feed at least ${want} mm`);
  }
  return out;
}

/** "2.5× the 0.6 mm drop" beside a feed field, so the feed is always read against the drop it feeds. */
export function feedRatioLabel(feedMm: number, dropMm: number): string {
  if (!(dropMm > 0)) return "";
  const ratio = cleanNum(Math.round((feedMm / dropMm) * 10) / 10);
  const base = `${ratio}× the ${cleanNum(dropMm)} mm drop`;
  return feedMm / dropMm >= MIN_FEED_RATIO ? base : `${base} — too little, feed ≥ ${cleanNum(MIN_FEED_RATIO * dropMm)}`;
}
