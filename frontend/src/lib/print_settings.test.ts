import { test } from "node:test";
import assert from "node:assert/strict";
import type { PrintSettings } from "./print_settings.ts";
import { CAMERA_TRAVEL_SPEED, CAPTURE_STAGES, DEFAULT_PLAN, compilePrint, purgePosition, feedRatioLabel, feedRatioWarnings, roles, describeStep, multipassMismatch, spitScheduleLabel, toggleCaptureStage, totalLayers, totalThickness, validate } from "./print_settings.ts";

test("multipassMismatch warns only when the slicer declared a factor the print doesn't match", () => {
  assert.equal(multipassMismatch(3, 1), true);
  assert.equal(multipassMismatch(3, 3), false);
  assert.equal(multipassMismatch(null, 1), false);
  assert.equal(multipassMismatch(undefined, 2), false);
  assert.equal(multipassMismatch(0, 1), false); // 0 isn't a real multipass factor
});

test("toggleCaptureStage removes a present stage, keeping canonical order", () => {
  assert.deepEqual(toggleCaptureStage(["pre_jet", "post_jet", "post_heat"], "post_jet"), ["pre_jet", "post_heat"]);
});

test("toggleCaptureStage adds a missing stage in canonical order (not append order)", () => {
  assert.deepEqual(toggleCaptureStage(["post_heat"], "pre_jet"), ["pre_jet", "post_heat"]);
});

test("toggleCaptureStage drops unknown stages and can empty the set", () => {
  assert.deepEqual(toggleCaptureStage(["post_jet", "bogus"], "post_jet"), []);
  assert.deepEqual(toggleCaptureStage([], "nope"), []);
});

test("the default plan enables all three capture stages", () => {
  assert.deepEqual(DEFAULT_PLAN.capture_stages_enabled, [...CAPTURE_STAGES]);
  assert.equal("capture_hold_s" in DEFAULT_PLAN, false); // the fixed hold was removed in 0.49.0
});

test("science stages stop at the calibrated pose, then wait for the stored still (no fixed hold)", () => {
  const p = {
    ...DEFAULT_PLAN,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 1 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
    capture_stages: true,
    capture_recoater_mm: 454.4,
    capture_settle_s: 0.5,
  };
  const steps = compilePrint(p);
  for (const stage of CAPTURE_STAGES) {
    const i = steps.findIndex((s) => s.label === `capture:${stage}`);
    assert.ok(i >= 3);
    assert.deepEqual([steps[i - 3].kind, steps[i - 3].axis, steps[i - 3].value], ["move_abs", 4, 454.4]);
    assert.equal(steps[i - 2].kind, "wait");
    assert.equal(steps[i - 1].label, "camera settle");
    // hold until the operator has STORED the still (mirrors backend compile_print)
    assert.deepEqual([steps[i + 1].kind, steps[i + 1].value, steps[i + 1].label], ["await_capture", 10, "wait for science still"]);
  }
});

test("defaults match V1.py and the backend", () => {
  // thin 0.2*2 + printing 2*10 + postcoat 5*1 = 25.4 mm over 13 layers (thick precoats now prime)
  assert.ok(Math.abs(totalThickness(DEFAULT_PLAN) - 25.4) < 1e-9);
  assert.equal(totalLayers(DEFAULT_PLAN), 13);
  assert.deepEqual(validate(DEFAULT_PLAN), []);
});

test("postcoat counts as N layers, just like precoats", () => {
  // Regression: the Job page postcoat control used to hardcode n_layers:1, so multiple
  // postcoats collapsed to a single layer in the counter. totalLayers must count them all.
  const p = { ...DEFAULT_PLAN, postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 3 } };
  // base 13 = thin 2 + printing 10 + postcoat 1; bumping postcoat 1->3 adds 2 => 15.
  assert.equal(totalLayers(p), 15);
  assert.equal(compilePrint(p).filter((s) => s.phase === "postcoat" && s.kind === "mark" && s.label === "layer_start").length, 3);
});

test("printability and travel reasons", () => {
  const bad = { ...DEFAULT_PLAN, printing: { ...DEFAULT_PLAN.printing, n_layers: 100 } };
  assert.match(validate(bad)[0], /thickness/);
  assert.match(validate({ ...DEFAULT_PLAN, recoater_end_mm: 5000 })[0], /recoater_end_mm/);
});

test("a build past the piston's max travel is flagged, honoring the settable per-cylinder limit", () => {
  assert.deepEqual(validate(DEFAULT_PLAN), []); // default part_max 72 = build_piston_max 72 → valid
  const deep = { ...DEFAULT_PLAN, part_max_mm: 90 }; // past the 72 mm limit
  assert.ok(validate(deep).some((r) => /max travel/.test(r)));
  const raised = { ...deep, build_piston_max_mm: 100 }; // looser cylinder set to 100 mm
  assert.ok(!validate(raised).some((r) => /max travel/.test(r)));
});

test("compile matches the backend order for one print layer (53 steps, heater on)", () => {
  const one = { ...DEFAULT_PLAN, build_backlash_mm: 0, // V1.py-faithful baseline (default is now 0.15)
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 1 }, postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 }, heater_enabled: true };
  const steps = compilePrint(one);
  // 12 setup (gantry homes + profiles, no printhead park) + 8 phase setup + 27 layer + 6 finish = 53 (the 3 = wait, feed clear of printhead, wait).
  // The layer is 24 (not 26): no end-of-layer recoater->950 reposition — it moves out to the spread
  // start only at the NEXT layer's start, after that layer's feed preload (anti-backlash bug fix).
  assert.equal(steps.length, 53);
  assert.equal(steps[20].label, "layer_start");
  assert.equal(steps[46].label, "layer_end");
  assert.equal(steps[46].part_height_mm, 2);
  assert.deepEqual(steps.map((s) => s.index), [...Array(53).keys()]);
  // part drop is the FIRST layer move (V1.py order), before the recoater reposition
  const layer = steps.slice(20).map((s) => [s.kind, s.axis, s.value] as const);
  assert.deepEqual(layer[1], ["move_rel", 1, 2]);          // part drop 2.0 (PART=1)
  assert.deepEqual(layer[3], ["move_abs", 4, one.recoater_end_mm]); // then recoater reposition (RECOATER=4)
  // setup emits no axis move (printhead never parked at 250)
  assert.equal(steps.filter((s) => s.phase === "setup" && (s.kind === "move_abs" || s.kind === "move_rel")).length, 0);
});

test("printing layer: multi-pass jetting + pre-heater drop and return-up", () => {
  const p = { ...DEFAULT_PLAN,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, layer_thickness_mm: 0.2, n_layers: 1 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
    n_jet_passes: 2, pre_heater_drop_mm: 0.1, heater_enabled: true };
  const ks = compilePrint(p).map((s) => [s.kind, s.axis, s.value] as const);
  const jet = ks.flatMap((k, i) =>
    k[0] === "move_abs" && k[1] === 3 && k[2] === p.printhead_end_mm ? [i] : []);
  assert.equal(jet.length, 2); // two jet passes
  const iDrop = ks.findIndex((k) => k[0] === "move_rel" && k[1] === 1 && k[2] === p.pre_heater_drop_mm);
  const iHeaterOn = ks.findIndex((k) => k[0] === "heater" && k[2] === 1);
  const iUp = ks.findIndex((k, i) =>
    k[0] === "move_rel" && k[1] === 1 && k[2] === -p.pre_heater_drop_mm && i > iHeaterOn);
  assert.ok(Math.max(...jet) < iDrop && iDrop < iHeaterOn && iHeaterOn < iUp);
});

test("absolute_layer_seat emits absolute cumulative seat_part targets (no accumulation)", () => {
  const base = { ...DEFAULT_PLAN,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 2, layer_thickness_mm: 0.2 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
    heater_enabled: true, pre_heater_drop_mm: 1.0, build_backlash_mm: 0.1 };
  // default OFF: relative move_rel, no seat_part
  assert.equal(DEFAULT_PLAN.absolute_layer_seat, false);
  assert.ok(compilePrint(base).some((s) => s.kind === "move_rel" && s.axis === 1));
  assert.ok(!compilePrint(base).some((s) => s.kind === "seat_part"));
  // ON: absolute seat targets are cumulative (layer 1 -> 0.2, layer 2 -> 0.4), not relative
  const on = { ...base, absolute_layer_seat: true };
  const seats = compilePrint(on).filter((s) => s.kind === "seat_part" && s.axis === 1)
    .map((s) => [s.layer, Number(s.value!.toFixed(4))] as const);
  assert.deepEqual(seats, [
    [1, 0.3], [1, 0.2], [1, 0.2],   // descent overshoot+return, then post-heat re-seat
    [2, 0.5], [2, 0.4], [2, 0.4],
  ]);
});

test("imaged printing layers stay on the build downstroke (Matt 2026-12-12: never reverse the piston)", () => {
  const base = { ...DEFAULT_PLAN,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, layer_thickness_mm: 0.2, n_layers: 1 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
    build_backlash_mm: 0 };
  const partMoves = (p: typeof base) => compilePrint(p)
    .filter((s) => s.kind === "move_rel" && s.axis === 1).map((s) => s.value);
  // captures on: one downward drop of exactly the layer thickness — no up-seat
  const on = { ...base, capture_stages: true, capture_stages_enabled: ["pre_jet"] };
  assert.deepEqual(partMoves(on), [0.2]);
  // captures off: unchanged single down move
  const off = { ...base, capture_stages: false };
  assert.deepEqual(partMoves(off), [0.2]);
  // build_backlash_mm > 0 is the opt-in up-return (off by default)
  const big = { ...on, build_backlash_mm: 0.15 };
  assert.deepEqual(partMoves(big), [0.2 + 0.15, -0.15]);
});

test("heater off: printhead returns home, then layer_end with NO end-of-layer recoater reposition", () => {
  const p = { ...DEFAULT_PLAN,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 1 }, postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
    heater_enabled: false };
  const ks = compilePrint(p).filter((s) => s.phase === "printing").map((s) => [s.kind, s.axis, s.value] as const);
  const iJet = ks.findIndex((k) => k[0] === "move_abs" && k[1] === 3 && k[2] === p.printhead_end_mm);
  assert.deepEqual(ks[iJet + 1], ["wait", null, null]);
  assert.deepEqual(ks[iJet + 2], ["move_abs", 3, p.printhead_home_mm]);   // printhead home (its own wait)
  assert.deepEqual(ks[iJet + 3], ["wait", null, null]);
  assert.equal(ks[iJet + 4][0], "mark"); // layer_end right after — no recoater->950 at layer end
  // the recoater's LAST move this layer is the spread home (5), not a reposition to the far end
  const rc = ks.filter((k) => k[0] === "move_abs" && k[1] === 4);
  assert.deepEqual(rc[rc.length - 1], ["move_abs", 4, p.recoater_home_mm]);
  assert.equal(ks.filter((k) => k[0] === "move_abs" && k[1] === 4 && k[2] === p.recoater_end_mm).length, 1);
});

test("compile of the full default plan: 13 layers, heights, resets", () => {
  const steps = compilePrint(DEFAULT_PLAN);
  // heater disabled by default -> no 425->600 sweep and no heater toggles anywhere
  assert.equal(steps.filter((s) => s.kind === "move_abs" && s.value === 600).length, 0);
  assert.equal(steps.filter((s) => s.kind === "heater").length, 0);
  // recoater set to 100 mm/s: setup profile + three non-empty phase setups = 4 (no per-layer resets)
  assert.equal(steps.filter((s) => s.kind === "set_speed" && s.axis === 4 && s.value === 100).length, 4);
  // the print begins at the thin precoats (part drops 0.2 each, 2 layers) then printing (2.0*10) =
  // 20.4 mm; postcoat is a cover pass (no part drop) so the stack stays 20.4.
  const ends = steps.filter((s) => s.label === "layer_end").map((s) => s.part_height_mm);
  assert.ok(Math.abs(ends[0] - 0.2) < 1e-9); // first thin_precoat layer (part down 0.2 mm)
  assert.ok(Math.abs(ends[1] - 0.4) < 1e-9); // second thin_precoat layer (part down 0.2 mm)
  assert.ok(Math.abs(ends[2] - 2.4) < 1e-9); // first printing layer (+2.0 mm)
  assert.ok(Math.abs((ends.at(-1) ?? 0) - 20.4) < 1e-9); // last (postcoat) layer keeps the stack
  assert.equal(steps.filter((s) => s.label === "layer_start").length, 13);
});

test("heater-on full plan sweeps 425->600 once per printing layer", () => {
  const steps = compilePrint({ ...DEFAULT_PLAN, heater_enabled: true });
  // one 425->600 sweep per printing layer (10); heater toggles on+off each = 20 (precoats never heat)
  assert.equal(steps.filter((s) => s.kind === "move_abs" && s.value === 600).length, 10);
  assert.equal(steps.filter((s) => s.kind === "heater").length, 20);
});

test("postcoat toggle off emits no postcoat steps", () => {
  assert.ok(compilePrint(DEFAULT_PLAN).some((s) => s.phase === "postcoat"));
  assert.ok(!compilePrint({ ...DEFAULT_PLAN, postcoat_enabled: false }).some((s) => s.phase === "postcoat"));
});

test("describeStep", () => {
  const s = compilePrint(DEFAULT_PLAN);
  assert.equal(describeStep(s[0]), "home printhead"); // primed start homes the gantries only
  assert.equal(describeStep(s[4]), "build speed 2.5 mm/s");
  assert.equal(describeStep(null), "—");
});

// Paper mode (2026-12-10) mirrors the backend: only the printhead moves, printing layers only.
test("paper mode compiles printhead-only steps for the printing layers", () => {
  const p = { ...DEFAULT_PLAN, paper_mode: true, heater_enabled: true, n_jet_passes: 2, postcoat_enabled: true,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 3 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 4 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 2 } };
  const steps = compilePrint(p);
  const moving = steps.filter((s) => ["home", "move_abs", "move_rel", "seat_part", "set_speed", "set_accel"].includes(s.kind));
  assert.deepEqual([...new Set(moving.map((s) => s.axis))], [3]);
  assert.equal(steps.filter((s) => s.kind === "mark" && s.label === "layer_start").length, 4);
  assert.equal(steps.filter((s) => s.kind === "move_abs" && s.axis === 3 && s.value === p.printhead_end_mm).length, 8);
  assert.equal(steps.filter((s) => s.kind === "heater").length, 0);
});

// 1a (2026-12-10): the pre-layer prep spit, worded by when it actually fires.
test("spitScheduleLabel names when the prep spit fires", () => {
  const p = { ...DEFAULT_PLAN, meteor_control: true, spit_count: 200 };
  assert.equal(spitScheduleLabel({ ...p, purge_mode: "per_layer" }), "before each layer");
  assert.equal(spitScheduleLabel({ ...p, purge_mode: "every_pass" }), "before each jet pass");
  assert.equal(spitScheduleLabel({ ...p, purge_mode: "every_n_layers", purge_every_n_layers: 5 }), "before every 5th layer");
  assert.equal(spitScheduleLabel({ ...p, spit_count: 0 }), "off");
  assert.equal(spitScheduleLabel({ ...p, meteor_control: false }), "off — needs Meteor control");
});

// Item 3 (2026-12-10): page 2 jetted on the RETURN stroke (mirrors backend _jet_passes_there_and_back).
test("return-pass jetting: out with page 1, back with page 2, home once", () => {
  const p = { ...DEFAULT_PLAN, paper_mode: true, meteor_control: true, meteor_trigger: "force_pd", pd_park_mm: 250, spit_count: 0, spit_interval_s: 0,
    printhead_end_mm: 900, n_jet_passes: 2, return_pass_jetting: true, return_pass_trigger: "force_pd_far",
    printing: { ...DEFAULT_PLAN.printing, n_layers: 1 } };
  const head = compilePrint(p).filter((s) => s.phase === "printing").flatMap((s) =>
    s.kind === "move_abs" && s.axis === 3 ? [`move ${s.value}`] : s.kind === "meteor_trigger" ? [`trigger ${s.value}`] : s.kind === "meteor_confirm" ? ["confirm"] : []);
  assert.deepEqual(head, ["move 250", "trigger 250", "move 900", "confirm", "trigger 900", "move 250", "confirm", `move ${p.printhead_home_mm}`]);
  assert.deepEqual(validate(p), []);
  assert.ok(validate({ ...p, n_jet_passes: 3 }).some((r) => r.includes("even")));
  assert.ok(validate({ ...p, meteor_control: false }).some((r) => r.includes("Meteor control")));
});

// Paper mode runs only the printing layers, so the layer count and thickness say so (screenshot review 2026-12-10).
test("paper mode counts only the printing layers", () => {
  const p = { ...DEFAULT_PLAN, paper_mode: true, postcoat_enabled: true,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 2 }, printing: { ...DEFAULT_PLAN.printing, n_layers: 4, layer_thickness_mm: 0.1 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 1 } };
  assert.equal(totalLayers(p), 4);
  assert.equal(totalLayers({ ...p, paper_mode: false }), 7);
});

test("the feed drops clear of the printhead after the spread, and the next feed-up adds it back", () => {
  const two = {
    ...DEFAULT_PLAN, capture_stages: false,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 2 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
  };
  assert.equal(DEFAULT_PLAN.feed_clear_mm, 0.5);
  const k = compilePrint(two).map((s) => [s.kind, s.axis, s.value]);
  const spread = k.findIndex((x) => x[0] === "move_abs" && x[1] === 4 && x[2] === two.recoater_home_mm);
  assert.deepEqual(k.slice(spread + 1, spread + 5), [["wait", null, null], ["move_rel", 2, 0.5], ["wait", null, null], ["move_abs", 3, two.printhead_end_mm]]);
  const feeds = k.filter((x) => x[0] === "move_rel" && x[1] === 2).map((x) => x[2]);
  assert.deepEqual(feeds, [-0.4, 0.5, -0.9, 0.5]);
  const off = compilePrint({ ...two, feed_clear_mm: 0 }).map((s) => [s.kind, s.axis, s.value]);
  const j = off.findIndex((x) => x[0] === "move_abs" && x[1] === 4 && x[2] === two.recoater_home_mm);
  assert.equal(off[j + 1][1], 3); // off: the jet trails the spread concurrently, as before
});

test("the feed running dry pauses for a refill and carries on (mirrors the backend)", () => {
  const p = {
    ...DEFAULT_PLAN, capture_stages: false, heater_enabled: false, feed_end_mm: 1.0,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 5, feed_thickness_mm: 0.4, layer_thickness_mm: 0.2 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
  };
  const steps = compilePrint(p);
  assert.equal(steps.filter((s) => s.label === "layer_end").length, 5);
  const hold = steps.findIndex((s) => s.kind === "hold");
  assert.equal(steps.slice(0, hold).filter((s) => s.label === "layer_end").length, 2);
  assert.deepEqual(steps.slice(hold - 4, hold).map((s) => [s.kind, s.axis, s.value]),
    [["move_abs", 4, p.recoater_home_mm], ["wait", null, null], ["move_abs", 2, p.feed_piston_max_mm], ["wait", null, null]]);
  assert.match(describeStep(steps[hold]), /refill/i);
});

test("feeding less than 2x the drop warns per phase (the 2026-12-14 1:1 precoat short shots)", () => {
  const p = {
    ...DEFAULT_PLAN, paper_mode: false,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 2, layer_thickness_mm: 0.4, feed_thickness_mm: 0.4 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 254, layer_thickness_mm: 0.1, feed_thickness_mm: 0.4 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 1, layer_thickness_mm: 5, feed_thickness_mm: 0 },
  };
  const w = feedRatioWarnings(p);
  assert.equal(w.length, 1); // only the 1:1 thin precoat; printing is 4x; postcoat holds the part
  assert.match(w[0], /thin precoat feeds 0\.4 mm per 0\.4 mm drop \(1x\)/);
  assert.match(w[0], /at least 0\.8 mm/);
  assert.deepEqual(feedRatioWarnings({ ...p, thin_precoat: { ...p.thin_precoat, feed_thickness_mm: 0.8 } }), []);
  assert.deepEqual(feedRatioWarnings({ ...p, thin_precoat: { ...p.thin_precoat, n_layers: 0 } }), []);
  assert.deepEqual(feedRatioWarnings({ ...p, paper_mode: true }), []); // paper: no powder
});

test("each feed field names its ratio to the drop it feeds", () => {
  assert.equal(feedRatioLabel(1.5, 0.6), "2.5× the 0.6 mm drop");
  assert.equal(feedRatioLabel(0.5, 0.1), "5× the 0.1 mm drop");
  assert.equal(feedRatioLabel(0.4, 0.4), "1× the 0.4 mm drop — too little, feed ≥ 0.8");
  assert.equal(feedRatioLabel(0.4, 0), ""); // no drop, nothing to compare
});

// ---- flipped bed layout (mirrors backend tests/test_flipped_bed.py) ----------------------------
const FLIP_POS = { flip_spread_start_mm: 250, flip_spread_end_mm: 960, flip_capture_mm: 860, flip_printhead_end_mm: 400 };
const flippedPlan = (nPrint = 2, extra: Partial<typeof DEFAULT_PLAN> = {}) => ({
  ...DEFAULT_PLAN, ...FLIP_POS, bed_layout: "flipped", heater_enabled: false, capture_stages: false, postcoat_enabled: false,
  thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
  printing: { ...DEFAULT_PLAN.printing, n_layers: nPrint, layer_thickness_mm: 0.1, feed_thickness_mm: 0.3 },
  ...extra,
});
const ks = (p: typeof DEFAULT_PLAN) => compilePrint(p).map((s) => [s.kind, s.axis, s.value] as [string, number | null, number | null]);

test("flipped: roles swap and the build (motor 2) only drops, the feed (motor 1) only rises", () => {
  assert.deepEqual(roles(DEFAULT_PLAN), [1, 2]);
  assert.deepEqual(roles(flippedPlan()), [2, 1]);
  const k = ks(flippedPlan());
  const build = k.filter((x) => x[0] === "move_rel" && x[1] === 2);
  const feed = k.filter((x) => x[0] === "move_rel" && x[1] === 1);
  assert.ok(build.length > 0 && build.every((x) => (x[2] ?? 0) > 0));
  assert.ok(feed.length > 0 && feed.every((x) => (x[2] ?? 0) < 0));
});

test("flipped: layer order is start, feed up, spread, drop, then return with the jet", () => {
  const p = flippedPlan();
  const k = compilePrint(p).filter((s) => s.layer === 2).map((s) => [s.kind, s.axis, s.value]);
  const idx = (t: unknown[]) => k.findIndex((x) => JSON.stringify(x) === JSON.stringify(t));
  const start = idx(["move_abs", 4, 250]), spread = idx(["move_abs", 4, 960]), back = idx(["move_abs", 4, p.recoater_home_mm]);
  const feedUp = k.findIndex((x) => x[0] === "move_rel" && x[1] === 1);
  const drop = k.findIndex((x) => x[0] === "move_rel" && x[1] === 2);
  assert.ok(start < feedUp && feedUp < spread && spread < drop && drop < back);
  assert.deepEqual(k[back + 1], ["move_abs", 3, 400]);
  assert.ok(!ks(p).some((x) => x[0] === "move_abs" && x[1] === 3 && x[2] === 900));
});

test("flipped: total descent is every layer plus one, the first drop before the first spread", () => {
  const p = flippedPlan(3, { thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 2, layer_thickness_mm: 0.2, feed_thickness_mm: 0.6 } });
  const k = ks(p);
  const sum = k.filter((x) => x[0] === "move_rel" && x[1] === 2).reduce((a, x) => a + (x[2] ?? 0), 0);
  assert.ok(Math.abs(sum - 0.8) < 1e-9);
  assert.ok(k.findIndex((x) => x[0] === "move_rel" && x[1] === 2) < k.findIndex((x) => x[0] === "move_abs" && x[1] === 4 && x[2] === 960));
});

test("flipped: captures at max recoater speed, one per printing layer, the last after the final layer", () => {
  const p = flippedPlan(3, { capture_stages: true, capture_stages_enabled: ["post_jet"] });
  const steps = compilePrint(p);
  const marks = steps.filter((s) => s.label === "capture:post_jet");
  assert.equal(marks.length, 3);
  const lastEnd = Math.max(...steps.filter((s) => s.label === "layer_end").map((s) => s.index));
  assert.ok(marks[2].index > lastEnd);
  for (const m of marks) {
    const speeds = steps.slice(0, m.index).filter((s) => s.kind === "set_speed" && s.axis === 4);
    assert.equal(speeds[speeds.length - 1].value, CAMERA_TRAVEL_SPEED);
  }
});

test("flipped: heater sweeps the left cylinder", () => {
  const k = ks(flippedPlan(2, { heater_enabled: true, flip_heater_start_mm: 820, flip_heater_end_mm: 900 }));
  assert.ok(k.some((x) => x[0] === "move_abs" && x[1] === 4 && x[2] === 820));
  assert.ok(!k.some((x) => x[0] === "move_abs" && x[1] === 4 && x[2] === DEFAULT_PLAN.heater_start_mm));
});

test("flipped: START refused until the positions are measured; standard ignores them", () => {
  const bare = { ...DEFAULT_PLAN, bed_layout: "flipped" };
  const r = validate(bare).join(" ");
  for (const f of Object.keys(FLIP_POS)) assert.match(r, new RegExp(f));
  assert.ok(!validate(flippedPlan()).some((x) => x.includes("flip")));
  const plain = compilePrint(DEFAULT_PLAN).map((s) => [s.kind, s.axis, s.value, s.label]);
  assert.deepEqual(compilePrint({ ...DEFAULT_PLAN, ...FLIP_POS, flip_reseat_before_jet: true }).map((s) => [s.kind, s.axis, s.value, s.label]), plain);
});

test("flipped: an unmeasured plan compiles setup only, and the last still precedes the postcoat", () => {
  const bare = compilePrint({ ...DEFAULT_PLAN, bed_layout: "flipped" });
  assert.equal(bare.filter((s) => s.label === "layer_start").length, 0);
  assert.ok(bare.every((s) => s.value === null || Number.isFinite(s.value)));
  const steps = compilePrint(flippedPlan(2, { capture_stages: true, capture_stages_enabled: ["post_jet"], postcoat_enabled: true }));
  const lastCap = Math.max(...steps.filter((s) => s.label === "capture:post_jet").map((s) => s.index));
  const firstPost = Math.min(...steps.filter((s) => s.phase === "postcoat" && s.label === "layer_start").map((s) => s.index));
  assert.ok(lastCap < firstPost);
});

test("flipped paper test only needs the jet end", () => {
  const p = { ...DEFAULT_PLAN, bed_layout: "flipped", paper_mode: true, flip_printhead_end_mm: 400 };
  assert.ok(!validate(p).some((x) => x.includes("flip")));
  assert.ok(validate({ ...p, flip_printhead_end_mm: null }).some((x) => x.includes("flip_printhead_end_mm")));
});

test("spit defaults to 1500 per purge window (fires only under Meteor control)", () => {
  assert.equal(DEFAULT_PLAN.spit_count, 1500);
  assert.equal(compilePrint(DEFAULT_PLAN).some((s) => s.kind === "meteor_spit"), false);
});

// Lab 2026-12-15: between layers the head waits over the spittoon so it can keep spitting.
test("the head waits over the spittoon between layers when it spits between them (mirrors backend)", () => {
  const p = { ...DEFAULT_PLAN, meteor_control: true, paper_mode: true, purge_position_mm: 12,
    printing: { ...DEFAULT_PLAN.printing, n_layers: 1 } };
  const head = compilePrint(p).filter((s) => s.kind === "move_abs" && s.axis === 3).map((s) => s.value);
  assert.equal(DEFAULT_PLAN.spit_interval_s, 2.5);
  assert.equal(head[head.length - 1], 12);
  const off = compilePrint({ ...p, spit_interval_s: 0 }).filter((s) => s.kind === "move_abs" && s.axis === 3).map((s) => s.value);
  assert.equal(off[off.length - 1], p.printhead_home_mm);
});

// Lab 2026-12-15: "we might want to jet 2 or 3 times before the pass" (mirrors backend)
test("the prime before a pass repeats spit_count prime_repeats times, spit_settle_s apart", () => {
  const p = { ...DEFAULT_PLAN, meteor_control: true, paper_mode: true, spit_count: 800, prime_repeats: 3, spit_settle_s: 0.3,
    printing: { ...DEFAULT_PLAN.printing, n_layers: 1 } };
  const steps = compilePrint(p);
  const trig = steps.findIndex((s) => s.kind === "meteor_trigger");
  const win = steps.slice(0, trig).filter((s) => s.kind === "meteor_spit" || s.kind === "dwell").slice(-6).map((s) => [s.kind, s.value]);
  assert.deepEqual(win, [["meteor_spit", 800], ["dwell", 0.3], ["meteor_spit", 800], ["dwell", 0.3], ["meteor_spit", 800], ["dwell", 0.3]]);
});

// Matt 2026-12-16 (mirrors backend): with post-jet stills at an overhead pose, printed layer 1 also
// stops at the capture position for a still of the precoated bed BEFORE its build drop and recoat.
test("science print: a still of the precoated bed before printed layer 1's drop and recoat", () => {
  const p = {
    ...DEFAULT_PLAN,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 2 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 3 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
    capture_stages: true, capture_stages_enabled: ["post_jet"], capture_recoater_mm: 462, capture_settle_s: 0.5,
  };
  const steps = compilePrint(p);
  const first = steps.findIndex((s) => s.phase === "printing" && s.label === "layer_start");
  const caps = steps.flatMap((s, i) => (s.label === "capture:post_jet" ? [i] : []));
  assert.equal(caps.length, 4);
  assert.ok(caps[0] < first);
  assert.deepEqual([steps[caps[0] - 3].kind, steps[caps[0] - 3].axis, steps[caps[0] - 3].value], ["move_abs", 4, 462]);
  assert.equal(steps[caps[0] + 1].kind, "await_capture");
  // without an overhead pose (fixed camera) nothing changes
  assert.equal(compilePrint({ ...p, capture_recoater_mm: 0 }).filter((s) => s.label === "capture:post_jet").length, 3);
});

// Matt 2026-12-21: after jetting, the recoater drove to the camera pose over the fresh layer AT the
// print plane and dragged the green part. Mirrors backend test_science_stills_drop_the_part_clear...
test("science stills drop the part clear before the recoater crosses it", () => {
  for (const absolute of [false, true]) {
    const plan: PrintSettings = {
      ...DEFAULT_PLAN,
      thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 2 },
      printing: { ...DEFAULT_PLAN.printing, n_layers: 3 },
      postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
      capture_stages: true, capture_stages_enabled: ["post_jet"],
      capture_recoater_mm: 462, capture_settle_s: 0.5, absolute_layer_seat: absolute,
    };
    assert.equal(plan.capture_clearance_mm, 1);
    let depth = 0; let plane: number | null = null;
    const clear: number[] = []; const spreads: number[] = [];
    for (const s of compilePrint(plan)) {
      const v = s.value ?? 0;
      if (s.axis === 1 && s.kind === "move_rel") depth += v;
      else if (s.axis === 1 && s.kind === "seat_part") depth = v;
      else if (s.phase === "printing" && s.axis === 3 && s.kind === "move_abs") plane = plane ?? depth;
      else if (s.axis === 2 && s.kind === "move_rel" && v < 0) plane = null;
      else if (s.axis === 4 && s.kind === "move_abs") {
        if (plane !== null) clear.push(Math.round((depth - plane) * 1e4) / 1e4);
        else if (s.phase === "printing" && v === plan.recoater_home_mm) spreads.push(Math.round(depth * 1e4) / 1e4);
      }
    }
    assert.ok(clear.length > 0 && Math.min(...clear) >= 1, `${absolute}: ${clear}`);
    const thin = plan.thin_precoat.layer_thickness_mm * plan.thin_precoat.n_layers;
    const t = plan.printing.layer_thickness_mm;
    assert.deepEqual(spreads, [1, 2, 3].map((k) => Math.round((thin + t * k) * 1e4) / 1e4));
    const off = compilePrint({ ...plan, capture_clearance_mm: 0 });
    assert.ok(!off.some((s) => s.label === "camera clearance"));
  }
});

test("a spittoon below the printhead home is raised to home (0 mm is unreachable mid-print)", () => {
  const p = { ...DEFAULT_PLAN, purge_position_mm: 0, printhead_home_mm: 5 };
  assert.equal(purgePosition(p), 5);
  assert.equal(purgePosition({ ...p, purge_position_mm: 12 }), 12);
});

test("jet trails spread toggle: the jet starts with the recoater return, no feed clear (mirrors the backend)", () => {
  const two = {
    ...DEFAULT_PLAN, capture_stages: false,
    thin_precoat: { ...DEFAULT_PLAN.thin_precoat, n_layers: 0 },
    printing: { ...DEFAULT_PLAN.printing, n_layers: 2 },
    postcoat: { ...DEFAULT_PLAN.postcoat, n_layers: 0 },
  };
  assert.equal(DEFAULT_PLAN.jet_trails_spread, false);
  const after = (p: typeof two) => {
    const k = compilePrint(p).filter((s) => s.layer === 2).map((s) => [s.kind, s.axis]);
    const i = k.findIndex((x, n) => x[0] === "move_abs" && x[1] === 4 && compilePrint(p).filter((s) => s.layer === 2)[n].value === p.recoater_home_mm);
    return k.slice(i + 1, i + 3);
  };
  assert.deepEqual(after(two), [["wait", null], ["move_rel", 2]]);
  const on = { ...two, jet_trails_spread: true };
  assert.deepEqual(after(on)[0], ["move_abs", 3]);
  assert.equal(compilePrint(on).filter((s) => s.label === "feed clear of printhead").length, 0);
});
