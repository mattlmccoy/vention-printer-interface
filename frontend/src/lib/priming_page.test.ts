import { test } from "node:test";
import assert from "node:assert/strict";
import { primingBudget, primingStatusLine, stepMoves } from "./priming_page.ts";

// The defaults of control/priming.py PrimingSettings.
const S = { part_top_mm: 0, feed_cavity_mm: 30, level_recoat_start_mm: 950, level_recoat_end_mm: 350, n_thick_precoats: 3, thick_feed_mm: 7 };

// ---- step moves: exactly the motor moves each walkthrough step issues -------------------------

test("build up: the build piston goes to the part-top target", () => {
  assert.deepEqual(stepMoves("build-up", S, null), [
    { n: 1, label: "Build piston to the top", axis: 1, mode: "abs", value: 0, key: "part_top_mm" },
  ]);
});

test("open feed: the recoater moves past the feed FIRST, then the feed piston drops to the cavity", () => {
  // 2026-12-14 (Matt): the recoater homes on the far side of the feed; moving it across after the
  // powder is poured pushes the mound off the printer. So it goes first, before any powder loading.
  assert.deepEqual(stepMoves("open-feed", S, null).map((m) => [m.n, m.axis, m.mode, m.value, m.key]),
    [[1, 4, "abs", 950, "level_recoat_start_mm"], [2, 2, "abs", 30, "feed_cavity_mm"]]);
});

test("open feed: the recoater target follows the level_recoat_start_mm setting (a flipped bed puts it on the other side)", () => {
  assert.equal(stepMoves("open-feed", { ...S, level_recoat_start_mm: 40 }, null)[0].value, 40);
});

test("thick precoat: recoater past the feed, feed UP (a negative relative move), spread", () => {
  const m = stepMoves("level", S, null);
  assert.deepEqual(m.map((x) => [x.n, x.axis, x.mode, x.value]), [[1, 4, "abs", 950], [2, 2, "rel", -7], [3, 4, "abs", 350]]);
  // an operator-edited feed amount replaces the saved one for this coat
  assert.equal(stepMoves("level", S, 4.5)[1].value, -4.5);
});

test("steps with no motor move have none; a missing target leaves the move unrunnable", () => {
  assert.deepEqual(stepMoves("amount", S, null), []);
  assert.deepEqual(stepMoves("load", S, null), []);
  assert.deepEqual(stepMoves("finish", S, null), []);
  assert.equal(stepMoves("build-up", null, null)[0].value, null);
});

// ---- powder budget bar -------------------------------------------------------------------------

test("before the thick precoats the need includes their feed and the margin", () => {
  const b = primingBudget({ feedDemandMm: 74.4, thickFeedMm: 21, marginMm: 5, feedPosMm: 100.4, feedReferenced: true, afterPrecoats: false });
  assert.equal(b.needMm, 100.4);
  assert.equal(b.tone, "bad"); // the run-out guard needs STRICTLY more than the need
  const ok = primingBudget({ feedDemandMm: 74.4, thickFeedMm: 21, marginMm: 5, feedPosMm: 101, feedReferenced: true, afterPrecoats: false });
  assert.equal(ok.tone, "ok");
});

test("after the thick precoats only the print's own feed is still needed", () => {
  const b = primingBudget({ feedDemandMm: 74.4, thickFeedMm: 21, marginMm: 5, feedPosMm: 80, feedReferenced: true, afterPrecoats: true });
  assert.equal(b.needMm, 74.4);
  assert.equal(b.tone, "ok");
});

test("an unhomed feed is unknown — never shown as enough", () => {
  const b = primingBudget({ feedDemandMm: 10, thickFeedMm: 21, marginMm: 5, feedPosMm: 0, feedReferenced: false, afterPrecoats: false });
  assert.equal(b.haveMm, null);
  assert.equal(b.tone, "warn");
  assert.match(b.text, /homed/);
});

test("no plan demand yet is unknown too", () => {
  assert.equal(primingBudget({ feedDemandMm: null, thickFeedMm: 21, marginMm: 5, feedPosMm: 50, feedReferenced: true, afterPrecoats: false }).tone, "warn");
});

// ---- one fixed status line ---------------------------------------------------------------------

test("a paused priming macro asks for the powder load with Resume + Abort", () => {
  const l = primingStatusLine({ state: "paused", macro: "priming", reason: "Load powder into the feed cavity, then Resume", step_index: 9, n_steps: 40 }, true);
  assert.equal(l.tone, "warn");
  assert.match(l.text, /Load powder/);
  assert.deepEqual(l.actions, ["resume", "abort"]);
});

test("a running macro shows its progress; a finished one offers capture", () => {
  assert.match(primingStatusLine({ state: "running", macro: "priming", reason: "", step_index: 10, n_steps: 40 }, true).text, /25%/);
  assert.deepEqual(primingStatusLine({ state: "done", macro: "priming", reason: "", step_index: 40, n_steps: 40 }, true).actions, ["capture"]);
});

test("idle / another macro / disconnected read plainly with no actions", () => {
  assert.equal(primingStatusLine(null, false).text, "not connected — connect to run priming moves");
  assert.deepEqual(primingStatusLine({ state: "idle", macro: null, reason: "", step_index: 0, n_steps: 0 }, true).actions, []);
  assert.match(primingStatusLine({ state: "running", macro: null, reason: "", step_index: 3, n_steps: 90 }, true).text, /print is running/);
});

// ---- redesign (2026-12-10): live strip cells, step-tile results, the powder alert, auto phases ----
import { readFileSync } from "node:fs";
import { axisCell, stepResults, powderAlert, autoPhases, recoaterClear } from "./priming_page.ts";

// ---- load powder: only once the recoater is verified out of the way -----------------------------

test("recoaterClear: at the start (within tolerance) and homed = clear to pour", () => {
  assert.deepEqual(recoaterClear({ start: 950, pos: 950.02, referenced: true }),
    { ok: true, tone: "ok", text: "recoater at the start (950 mm), clear of the feed ✓" });
});

test("recoaterClear: anywhere else warns not to pour and says where it should be", () => {
  assert.deepEqual(recoaterClear({ start: 950, pos: 0, referenced: true }),
    { ok: false, tone: "bad", text: "recoater at 0 mm, not at the start (950 mm): move it past the feed before pouring" });
});

test("recoaterClear: unhomed, unread or no start target is never reported clear", () => {
  assert.deepEqual(recoaterClear({ start: 950, pos: 950, referenced: false }),
    { ok: false, tone: "warn", text: "recoater not homed: can't confirm it is past the feed" });
  assert.deepEqual(recoaterClear({ start: 950, pos: null, referenced: true }),
    { ok: false, tone: "warn", text: "recoater position unknown: can't confirm it is past the feed" });
  assert.deepEqual(recoaterClear({ start: null, pos: 950, referenced: true }),
    { ok: false, tone: "warn", text: "recoater start target not set" });
});

// Captured from the lab PC operator (GET /api/priming + /api/primed), not invented.
const REAL = JSON.parse(readFileSync(new URL("./fixtures/priming_20261210.json", import.meta.url), "utf8"));
const RS: Record<string, number> = REAL.priming.settings;

test("axisCell shows the position and whether it is homed; unknown is a dash, never 0", () => {
  // Short status for the crowded strip (2026-12-10 spacing pass); the why goes in the tooltip.
  assert.deepEqual(axisCell(12.345, true), { value: "12.35 mm", sub: "homed", tone: "", tip: "" });
  assert.deepEqual(axisCell(0, false), { value: "0 mm", sub: "not homed", tone: "warn", tip: "Not homed since power-on: the position isn't trusted until the axis is homed." });
  assert.deepEqual(axisCell(null, null), { value: "—", sub: "no reading", tone: "warn", tip: "The controller isn't reporting this axis." });
});

test("powderAlert speaks only when the feed is verified short, and points at Open feed cavity", () => {
  const short = primingBudget({ feedDemandMm: 7.2, thickFeedMm: 21, marginMm: 5, feedPosMm: 0, feedReferenced: true, afterPrecoats: false });
  assert.deepEqual(powderAlert(short), {
    text: "The print, thick precoats and margin need 33.2 mm of feed; the feed holds 0 mm. Open the feed cavity to more than 33.2 mm.",
    step: "open-feed",
  });
  const enough = primingBudget({ feedDemandMm: 7.2, thickFeedMm: 21, marginMm: 5, feedPosMm: 50, feedReferenced: true, afterPrecoats: false });
  assert.equal(powderAlert(enough), null);
  const unhomed = primingBudget({ feedDemandMm: 7.2, thickFeedMm: 21, marginMm: 5, feedPosMm: 0, feedReferenced: false, afterPrecoats: false });
  assert.equal(powderAlert(unhomed), null);  // unverified ≠ short: the strip says "can't verify", no red alert
});

test("stepResults gives each step tile a live one-liner from real settings and the real primed status", () => {
  const budget = primingBudget({ feedDemandMm: 7.2, thickFeedMm: 21, marginMm: 5, feedPosMm: 0, feedReferenced: true, afterPrecoats: false });
  const r = stepResults({ s: RS, budget, pos: { part: 0, feed: 0, recoater: 950 }, referenced: { part: true, feed: true, recoater: true }, prime: REAL.primed.status });
  assert.deepEqual(r.map((x) => x.text), [
    "need 33.2 mm · cavity 50 mm",
    "at 0 mm · target 0 mm ✓",
    "feed at 0 mm · target 50 mm",
    "recoater at the start (950 mm), clear of the feed ✓",
    "3 × 7 mm feed",
    "primed for another plan",
  ]);
  assert.deepEqual(r.map((x) => x.tone), ["ok", "ok", "bad", "ok", "", "warn"]);
});

test("stepResults: a cavity target smaller than the need warns on Amount; an unhomed axis never shows ✓", () => {
  const budget = primingBudget({ feedDemandMm: 40, thickFeedMm: 21, marginMm: 5, feedPosMm: null, feedReferenced: false, afterPrecoats: false });
  const r = stepResults({ s: RS, budget, pos: { part: 0, feed: null, recoater: 0 }, referenced: { part: false, feed: false, recoater: true }, prime: { state: "ready", reason: "" } });
  assert.equal(r[3].tone, "bad");  // the Load tile shows the recoater is still in the way
  assert.deepEqual(r[0], { text: "need 66 mm · cavity 50 mm", tone: "warn" });
  assert.deepEqual(r[1], { text: "build not homed", tone: "warn" });
  assert.deepEqual(r[2], { text: "feed not homed · target 50 mm", tone: "warn" });
  assert.deepEqual(r[5], { text: "captured for this plan ✓", tone: "ok" });
});

test("autoPhases lists the automatic routine in compile_priming_setup order from the real settings", () => {
  assert.deepEqual(autoPhases(RS), [
    { text: "Build piston to the top (0 mm)", pause: false },
    { text: "Feed piston up to flush, then down to the cavity depth (50 mm)", pause: false },
    { text: "Recoater to the start (950 mm)", pause: false },
    { text: "Pause — pour powder until the cavity is full and level, then Resume", pause: true },
    { text: "3 thick precoats: recoater to 950 mm → feed up 7 mm → spread to 350 mm", pause: false },
    { text: "Done — capture the primed bed", pause: false },
  ]);
});

test("the idle status line is one word; the how-to moves to its tooltip (spacing pass)", () => {
  assert.deepEqual(primingStatusLine({ state: "idle", macro: null, reason: "", step_index: 0, n_steps: 0 }, true),
    { tone: "idle", text: "ready", tip: "Run each step, or switch to Automatic to run the whole routine.", actions: [] });
});

test("powderAlert after the thick precoats names only the print's need (the budget then excludes precoats + margin)", () => {
  const after = primingBudget({ feedDemandMm: 7.2, thickFeedMm: 21, marginMm: 5, feedPosMm: 0, feedReferenced: true, afterPrecoats: true });
  assert.equal(powderAlert(after, true)?.text,
    "The print needs 7.2 mm of feed; the feed holds 0 mm. Open the feed cavity to more than 7.2 mm.");
});

// ---- settle drop (2026-12-11): load the build piston downward after raising it -----------------
const SD = { ...S, settle_drop_mm: 1 };

test("build up with a settle drop: to the top, then down by the drop (the print's direction)", () => {
  assert.deepEqual(stepMoves("build-up", SD, null), [
    { n: 1, label: "Build piston to the top", axis: 1, mode: "abs", value: 0, key: "part_top_mm" },
    { n: 2, label: "Settle drop — load it downward", axis: 1, mode: "abs", value: 1, key: "settle_drop_mm" },
  ]);
  // an operator without the setting (older version) or a 0 drop: just the top move
  assert.equal(stepMoves("build-up", { ...S, settle_drop_mm: 0 }, null).length, 1);
});

test("the build step's target is the settled position, not the top", () => {
  const r = stepResults({ s: SD, budget: primingBudget({ feedDemandMm: 1, thickFeedMm: 22, marginMm: 5, feedPosMm: 40, feedReferenced: true, afterPrecoats: false }),
    pos: { part: 1, feed: 30, recoater: null }, referenced: { part: true, feed: true, recoater: false }, prime: null });
  assert.deepEqual(r[1], { text: "at 1 mm · target 1 mm ✓", tone: "ok" });
});

test("autoPhases says the build piston drops after it reaches the top", () => {
  assert.equal(autoPhases({ ...RS, settle_drop_mm: 1 })[0].text, "Build piston to the top (0 mm), then down 1 mm to settle");
  assert.equal(autoPhases(RS)[0].text, "Build piston to the top (0 mm)");  // captured older operator: no drop
});

// ---- flipped bed layout: the walkthrough moves the right motors to the right places ----------
import { primingForLayout } from "./priming_page.ts";

test("flipped: the walkthrough builds on motor 2, feeds from motor 1, and spreads between the flipped positions", () => {
  const plan = { bed_layout: "flipped", flip_spread_start_mm: 250, flip_spread_end_mm: 960 };
  const { s: fs, build, feed } = primingForLayout(S, plan);
  assert.deepEqual([build, feed], [2, 1]);
  const up = stepMoves("build-up", fs, null, { build, feed });
  assert.ok(up.every((m) => m.axis === 2));
  const open = stepMoves("open-feed", fs, null, { build, feed });
  assert.deepEqual(open.map((m) => [m.axis, m.value]), [[4, 250], [1, S.feed_cavity_mm]]);
  const lvl = stepMoves("level", fs, null, { build, feed });
  assert.deepEqual(lvl.map((m) => [m.axis, m.value]), [[4, 250], [1, -S.thick_feed_mm], [4, 960]]);
});

test("flipped with unmeasured spread positions: those moves can't run", () => {
  const { s: fs, build, feed } = primingForLayout(S, { bed_layout: "flipped", flip_spread_start_mm: null, flip_spread_end_mm: null });
  const lvl = stepMoves("level", fs, null, { build, feed });
  assert.equal(lvl[0].value, null);
  assert.equal(lvl[2].value, null);
});

test("standard is unchanged", () => {
  const { s: ss, build, feed } = primingForLayout(S, { bed_layout: "standard" });
  assert.deepEqual([build, feed], [1, 2]);
  assert.deepEqual(stepMoves("level", ss, null, { build, feed }), stepMoves("level", S, null));
});
