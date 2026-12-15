/** Flipped bed layout per-layer sequence — exact mirror of backend control/flipped_compile.py.
 *  Motor 2 (left) builds, motor 1 feeds; spread right -> left; the build drops the NEXT layer right
 *  after the spread so the recoater's return clears the fresh layer; the printhead jets only over
 *  the left cylinder while the recoater heads home. Stills are taken at the start of the next layer
 *  (camera moves at the recoater's limit) plus one after the last printing layer. */
import type { PrintSettings, Step, StepKind } from "./print_settings.ts";
import { CAMERA_TRAVEL_SPEED, CAPTURE_TIMEOUT_S, PHASES, PRINTHEAD, RECOATER, roles } from "./print_settings.ts";

type Add = (phase: string, layer: number, kind: StepKind, axis?: number | null, value?: number | null, label?: string) => void;
type JetPasses = (add: Add, plan: PrintSettings, name: string, layerNo: number, printLayer: number) => void;

const DROP_PHASES = new Set<string>(["thin_precoat", "printing"]);
const FEED_FLOOR_MM = 0;

export function flippedLayers(out: Step[], plan: PrintSettings, setHeight: (h: number) => void, add: Add, jetPasses: JetPasses): Step[] {
  const [build, feed] = roles(plan);
  const need = [plan.flip_spread_start_mm, plan.flip_spread_end_mm, plan.flip_capture_mm, plan.flip_printhead_end_mm]
    .concat(plan.heater_enabled ? [plan.flip_heater_start_mm, plan.flip_heater_end_mm] : []);
  if (need.some((v) => v == null)) return out; // validate() refuses START until measured
  const jetPlan = { ...plan, printhead_end_mm: plan.flip_printhead_end_mm ?? plan.printhead_end_mm };
  const feedMax = plan.bed_layout === "flipped" ? plan.build_piston_max_mm : plan.feed_piston_max_mm;
  const captures = plan.capture_stages && plan.capture_stages_enabled.includes("post_jet");
  const drops: number[] = [];
  for (const name of PHASES) if (DROP_PHASES.has(name)) for (let i = 0; i < plan[name].n_layers; i++) drops.push(plan[name].layer_thickness_mm);
  let dropIdx = -1;
  let height = 0;
  let feedPos = plan.feed_end_mm;
  let layerNo = 0;
  let printLayer = 0;
  let exhausted = false;

  const drop = (phase: string, layer: number, mm: number) => {
    height += mm; setHeight(height);
    const seat = plan.build_backlash_mm;
    if (plan.absolute_layer_seat) {
      add(phase, layer, "seat_part", build, height + seat); add(phase, layer, "wait");
      add(phase, layer, "seat_part", build, height, "build seat"); add(phase, layer, "wait");
    } else {
      add(phase, layer, "move_rel", build, mm + seat); add(phase, layer, "wait");
      if (seat > 0) { add(phase, layer, "move_rel", build, -seat, "build backlash return"); add(phase, layer, "wait"); }
    }
  };
  const capture = (phase: string, layer: number, restore: number) => {
    add(phase, layer, "set_speed", RECOATER, CAMERA_TRAVEL_SPEED, "camera travel");
    add(phase, layer, "move_abs", RECOATER, plan.flip_capture_mm);
    add(phase, layer, "wait");
    if (plan.capture_settle_s > 0) add(phase, layer, "dwell", null, plan.capture_settle_s, "camera settle");
    add(phase, layer, "mark", null, null, "capture:post_jet");
    add(phase, layer, "await_capture", null, CAPTURE_TIMEOUT_S, "wait for science still");
    add(phase, layer, "set_speed", RECOATER, restore);
  };

  for (const name of PHASES) {
    if (name === "postcoat" && !plan.postcoat_enabled) continue;
    const ph = plan[name];
    if (ph.n_layers === 0) continue;
    add(name, layerNo, "set_speed", build, ph.part_speed); add(name, layerNo, "set_accel", build, ph.part_accel);
    add(name, layerNo, "set_speed", feed, ph.feed_speed); add(name, layerNo, "set_accel", feed, ph.feed_accel);
    add(name, layerNo, "set_speed", RECOATER, ph.recoater_speed); add(name, layerNo, "set_accel", RECOATER, ph.recoater_accel);
    add(name, layerNo, "set_speed", PRINTHEAD, ph.printhead_speed); add(name, layerNo, "set_accel", PRINTHEAD, ph.printhead_accel);
    for (let i = 0; i < ph.n_layers; i++) {
      if (ph.feed_thickness_mm > 0 && feedPos - ph.feed_thickness_mm <= FEED_FLOOR_MM) {
        add(name, layerNo + 1, "move_abs", RECOATER, plan.recoater_home_mm); add(name, layerNo + 1, "wait");
        if (feedMax - ph.feed_thickness_mm <= FEED_FLOOR_MM) { add(name, layerNo + 1, "mark", null, null, "feed_exhausted"); exhausted = true; break; }
        add(name, layerNo + 1, "move_abs", feed, feedMax, "lower feed for refill"); add(name, layerNo + 1, "wait");
        add(name, layerNo + 1, "hold", null, null, "Feed refill: fill the feed with powder to flush, level it, then Resume");
        feedPos = feedMax;
      }
      layerNo += 1;
      const dropPhase = DROP_PHASES.has(name);
      add(name, layerNo, "mark", null, null, "layer_start");
      if (name === "printing") {
        printLayer += 1;
        if (captures && printLayer > 1) capture(name, layerNo, ph.recoater_speed);
      }
      if (dropPhase && dropIdx < 0) { dropIdx = 0; drop(name, layerNo, drops[0]); }
      const preload = ph.feed_thickness_mm > 0 ? plan.feed_backlash_mm : 0;
      if (preload > 0) { add(name, layerNo, "move_rel", feed, preload, "feed backlash preload down"); add(name, layerNo, "wait"); }
      add(name, layerNo, "move_abs", RECOATER, plan.flip_spread_start_mm); add(name, layerNo, "wait");
      if (ph.feed_thickness_mm > 0) {
        add(name, layerNo, "move_rel", feed, -(ph.feed_thickness_mm + preload), "feed up"); add(name, layerNo, "wait");
        add(name, layerNo, "dwell", null, plan.settle_s);
        feedPos -= ph.feed_thickness_mm;
      }
      add(name, layerNo, "move_abs", RECOATER, plan.flip_spread_end_mm, "spread"); add(name, layerNo, "wait");
      const plane = height;
      if (dropPhase) { const nxt = dropIdx + 1 < drops.length ? drops[dropIdx + 1] : drops[dropIdx]; dropIdx += 1; drop(name, layerNo, nxt); }
      if (name !== "printing") {
        add(name, layerNo, "move_abs", RECOATER, plan.recoater_home_mm); add(name, layerNo, "wait");
        add(name, layerNo, "mark", null, null, "layer_end");
        continue;
      }
      const reseat = plan.flip_reseat_before_jet && dropPhase;
      const lowered = height;
      if (reseat) { height = plane; setHeight(height); add(name, layerNo, "seat_part", build, plane, "re-seat to the layer plane"); add(name, layerNo, "wait"); }
      add(name, layerNo, "move_abs", RECOATER, plan.recoater_home_mm);
      jetPasses(add, jetPlan, name, layerNo, printLayer);
      if (reseat) { height = lowered; setHeight(height); add(name, layerNo, "seat_part", build, lowered, "drop for the next layer"); add(name, layerNo, "wait"); }
      if (plan.pre_heater_drop_mm > 0) { add(name, layerNo, "move_rel", build, plan.pre_heater_drop_mm, "pre-heater drop"); add(name, layerNo, "wait"); }
      if (plan.heater_enabled) {
        add(name, layerNo, "move_abs", RECOATER, plan.flip_heater_start_mm); add(name, layerNo, "wait");
        add(name, layerNo, "heater", null, 1);
        add(name, layerNo, "set_speed", RECOATER, plan.heater_speed); add(name, layerNo, "set_accel", RECOATER, plan.heater_accel);
        add(name, layerNo, "move_abs", RECOATER, plan.flip_heater_end_mm); add(name, layerNo, "wait");
        add(name, layerNo, "heater", null, 0);
        add(name, layerNo, "set_speed", RECOATER, ph.recoater_speed); add(name, layerNo, "set_accel", RECOATER, ph.recoater_accel);
      }
      if (plan.pre_heater_drop_mm > 0) {
        if (plan.absolute_layer_seat) add(name, layerNo, "seat_part", build, height, "raise to layer (re-seat)");
        else add(name, layerNo, "move_rel", build, -plan.pre_heater_drop_mm, "raise to layer");
        add(name, layerNo, "wait");
      }
      add(name, layerNo, "mark", null, null, "layer_end");
    }
    if (exhausted) break;
    if (name === "printing" && captures && printLayer > 0) capture("printing", layerNo, plan.printing.recoater_speed); // before any postcoat
  }
  if (exhausted) {
    if (plan.meteor_control) add("finish", layerNo, "meteor_end", null, null, "stop + clear Meteor job");
    return out;
  }
  if (plan.meteor_control) add("finish", layerNo, "meteor_end", null, null, "stop + clear Meteor job");
  add("finish", layerNo, "home", PRINTHEAD); add("finish", layerNo, "wait");
  add("finish", layerNo, "home", RECOATER); add("finish", layerNo, "wait");
  add("finish", layerNo, "move_abs", build, plan.part_max_mm); add("finish", layerNo, "wait");
  return out;
}
