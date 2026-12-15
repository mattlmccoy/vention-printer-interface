// The priming page's model: which motor moves each walkthrough step issues, the powder budget bar,
// and the single status line. Kept pure so the physical moves (axis, direction, target) are tested.

import { fmtMmAuto } from "./format.ts";

/** One numbered move in a step's row. `value` is null when its target isn't loaded (unrunnable).
 *  Axes: 1 build piston, 2 feed piston, 4 recoater (positions are mm below flush for pistons). */
export interface StepMove { n: number; label: string; axis: number; mode: "abs" | "rel"; value: number | null; key: string }

const get = (s: Record<string, number> | null, k: string): number | null =>
  s && typeof s[k] === "number" ? s[k] : null;

/** The moves a walkthrough step runs, in order. Mirrors compile_priming_setup
 *  (control/priming.py): a thick precoat is recoater to start (past the feed) → feed UP by the
 *  feed amount (a NEGATIVE relative move: position is depth below flush) → spread across. The
 *  build piston never moves during precoats. `feedOverride` is the operator's per-coat amount. */
/** The priming settings this bed layout actually uses, and which motors are build/feed. Flipped
 *  (spec 2026-12-14-flipped-bed-design.md): motor 2 builds, motor 1 feeds, and the recoater spreads
 *  between the MEASURED flipped positions — absent until measured, so those moves can't run. */
export function primingForLayout(s: Record<string, number> | null, plan: { bed_layout?: unknown; flip_spread_start_mm?: unknown; flip_spread_end_mm?: unknown } | null | undefined): { s: Record<string, number> | null; build: number; feed: number } {
  if (!plan || plan.bed_layout !== "flipped" || !s) return { s, build: 1, feed: 2 };
  const out: Record<string, number> = { ...s };
  delete out.level_recoat_start_mm;
  delete out.level_recoat_end_mm;
  if (typeof plan.flip_spread_start_mm === "number") out.level_recoat_start_mm = plan.flip_spread_start_mm;
  if (typeof plan.flip_spread_end_mm === "number") out.level_recoat_end_mm = plan.flip_spread_end_mm;
  return { s: out, build: 2, feed: 1 };
}

export function stepMoves(id: string, s: Record<string, number> | null, feedOverride: number | null,
  ax: { build: number; feed: number } = { build: 1, feed: 2 }): StepMove[] {
  if (id === "build-up") {
    const top = get(s, "part_top_mm");
    const drop = get(s, "settle_drop_mm") ?? 0;  // absent = an operator without the setting
    const moves: StepMove[] = [{ n: 1, label: "Build piston to the top", axis: ax.build, mode: "abs", value: top, key: "part_top_mm" }];
    // Load the piston downward — the direction every print layer drop moves (2026-12-11 plane shift).
    if (drop > 0) moves.push({ n: 2, label: "Settle drop — load it downward", axis: ax.build, mode: "abs", value: top == null ? null : top + drop, key: "settle_drop_mm" });
    return moves;
  }
  if (id === "open-feed") {
    // The recoater crosses the feed FIRST, before any powder is poured: moving it over a filled
    // cavity pushes the mound off the printer (2026-12-14). Keyed to the setting, not a side.
    return [
      { n: 1, label: "Recoater to start (past the feed)", axis: 4, mode: "abs", value: get(s, "level_recoat_start_mm"), key: "level_recoat_start_mm" },
      { n: 2, label: "Feed piston down to open the cavity", axis: ax.feed, mode: "abs", value: get(s, "feed_cavity_mm"), key: "feed_cavity_mm" },
    ];
  }
  if (id === "level") {
    const feed = feedOverride != null && feedOverride > 0 ? feedOverride : get(s, "thick_feed_mm");
    return [
      { n: 1, label: "Recoater to start (past the feed)", axis: 4, mode: "abs", value: get(s, "level_recoat_start_mm"), key: "level_recoat_start_mm" },
      { n: 2, label: "Feed up — supply powder", axis: ax.feed, mode: "rel", value: feed == null ? null : -feed, key: "thick_feed_mm" },
      { n: 3, label: "Spread across the bed", axis: 4, mode: "abs", value: get(s, "level_recoat_end_mm"), key: "level_recoat_end_mm" },
    ];
  }
  return [];
}

export interface PrimingBudget { needMm: number | null; haveMm: number | null; tone: "ok" | "warn" | "bad"; text: string }

/** Needed vs in-the-feed powder, for the bar pinned on every step. Before the thick precoats the
 *  feed must also supply them (+ margin); after them only the print's own feed is left to supply.
 *  "In the feed" is the live feed depth, trusted only when the axis is homed. Like the print's
 *  run-out guard, enough means STRICTLY more than needed. */
export function primingBudget(i: {
  feedDemandMm: number | null; thickFeedMm: number; marginMm: number;
  feedPosMm: number | null; feedReferenced: boolean; afterPrecoats: boolean;
}): PrimingBudget {
  const needMm = i.feedDemandMm == null ? null
    : i.afterPrecoats ? i.feedDemandMm : i.feedDemandMm + i.thickFeedMm + i.marginMm;
  const haveMm = i.feedReferenced && i.feedPosMm != null ? i.feedPosMm : null;
  const what = i.afterPrecoats ? "the print needs" : "print + thick precoats + margin need";
  if (needMm == null) return { needMm, haveMm, tone: "warn", text: "the print's feed demand isn't loaded yet" };
  const need = `${what} ${fmtMmAuto(needMm, 1)}`;
  if (haveMm == null) {
    return { needMm, haveMm, tone: "warn", text: `${need} · can't verify the feed: it hasn't been homed since power-on` };
  }
  const have = `${fmtMmAuto(haveMm, 1)} in the feed`;
  return haveMm > needMm
    ? { needMm, haveMm, tone: "ok", text: `${need} · ${have}` }
    : { needMm, haveMm, tone: "bad", text: `${need} · only ${have} — open the cavity deeper` };
}

export interface StatusLine { tone: "ok" | "warn" | "idle"; text: string; tip?: string; actions: ("resume" | "abort" | "capture")[] }

/** One fixed line for the machine/macro state (replaces the banners that came and went). */
export function primingStatusLine(
  p: { state: string; macro: string | null; reason: string; step_index: number; n_steps: number } | null,
  connected: boolean,
): StatusLine {
  if (!connected || !p) return { tone: "idle", text: "not connected — connect to run priming moves", actions: [] };
  const active = p.state === "running" || p.state === "paused";
  if (p.macro === "priming") {
    if (p.state === "paused") {
      return { tone: "warn", text: `priming paused · ${p.reason || "load powder into the feed cavity, then Resume"}`, actions: ["resume", "abort"] };
    }
    if (p.state === "running") {
      const pct = p.n_steps ? Math.round((100 * p.step_index) / p.n_steps) : 0;
      return { tone: "ok", text: `priming running · ${pct}%`, actions: ["abort"] };
    }
    if (p.state === "done") return { tone: "ok", text: "priming complete · capture the primed bed", actions: ["capture"] };
  }
  if (active) return { tone: "warn", text: `a ${p.macro ?? "print"} is running — priming moves are locked`, actions: ["abort"] };
  return { tone: "idle", text: "ready", tip: "Run each step, or switch to Automatic to run the whole routine.", actions: [] };
}

// ---- redesign (2026-12-10): live strip cells, step-tile results, the powder alert, auto phases ----

export type Tone = "" | "ok" | "warn" | "bad";

/** One piston/recoater cell of the live strip. A position is only trusted once the axis is homed
 *  (incremental drives read ~0 after power-on), and an unknown reading is a dash, never 0. */
export function axisCell(pos: number | null | undefined, referenced: boolean | null | undefined): { value: string; sub: string; tone: Tone; tip: string } {
  if (pos == null) return { value: "—", sub: "no reading", tone: "warn", tip: "The controller isn't reporting this axis." };
  if (referenced !== true) return { value: fmtMmAuto(pos), sub: "not homed", tone: "warn", tip: "Not homed since power-on: the position isn't trusted until the axis is homed." };
  return { value: fmtMmAuto(pos), sub: "homed", tone: "", tip: "" };
}

/** The full-width alert: only when the feed is VERIFIED short (homed and not enough). An
 *  unverified feed is a warning in the strip, not a red alert. Points at the step that fixes it. */
export function powderAlert(b: PrimingBudget, afterPrecoats = false): { text: string; step: "open-feed" } | null {
  if (b.tone !== "bad" || b.needMm == null || b.haveMm == null) return null;
  const need = fmtMmAuto(b.needMm, 1);
  const who = afterPrecoats ? "The print needs" : "The print, thick precoats and margin need";
  return {
    text: `${who} ${need} of feed; the feed holds ${fmtMmAuto(b.haveMm, 1)}. Open the feed cavity to more than ${need}.`,
    step: "open-feed",
  };
}

const near = (a: number, b: number) => Math.abs(a - b) < 0.05;

/** Is the recoater verified out of the way (at its start, past the feed) so powder can be poured?
 *  Only a homed, read position at the start target counts; anything unknown is never "clear". */
export function recoaterClear(i: { start: number | null; pos: number | null; referenced: boolean }): { ok: boolean; tone: Tone; text: string } {
  if (i.start == null) return { ok: false, tone: "warn", text: "recoater start target not set" };
  if (!i.referenced) return { ok: false, tone: "warn", text: "recoater not homed: can't confirm it is past the feed" };
  if (i.pos == null) return { ok: false, tone: "warn", text: "recoater position unknown: can't confirm it is past the feed" };
  if (near(i.pos, i.start)) return { ok: true, tone: "ok", text: `recoater at the start (${fmtMmAuto(i.start)}), clear of the feed ✓` };
  return { ok: false, tone: "bad", text: `recoater at ${fmtMmAuto(i.pos)}, not at the start (${fmtMmAuto(i.start)}): move it past the feed before pouring` };
}

/** A live one-liner per walkthrough step (same order as WALKTHROUGH_STEPS), so the step tiles
 *  read as the state of the whole job. Never shows ✓ for an axis that isn't homed. */
export function stepResults(i: {
  s: Record<string, number> | null; budget: PrimingBudget;
  pos: { part: number | null; feed: number | null; recoater: number | null }; referenced: { part: boolean; feed: boolean; recoater: boolean };
  prime: { state: string; reason: string } | null;
}): { text: string; tone: Tone }[] {
  const cav = get(i.s, "feed_cavity_mm");
  const top0 = get(i.s, "part_top_mm");
  const top = top0 == null ? null : top0 + (get(i.s, "settle_drop_mm") ?? 0);  // where step 2 leaves it
  const need = i.budget.needMm;
  const amount = need == null
    ? { text: `need unknown · cavity ${fmtMmAuto(cav, 1)}`, tone: "warn" as Tone }
    : { text: `need ${fmtMmAuto(need, 1)} · cavity ${fmtMmAuto(cav, 1)}`, tone: (cav != null && cav > need ? "ok" : "warn") as Tone };

  const build = !i.referenced.part ? { text: "build not homed", tone: "warn" as Tone }
    : i.pos.part == null ? { text: "build position unknown", tone: "warn" as Tone }
    : top != null && near(i.pos.part, top) ? { text: `at ${fmtMmAuto(i.pos.part)} · target ${fmtMmAuto(top)} ✓`, tone: "ok" as Tone }
    : { text: `at ${fmtMmAuto(i.pos.part)} · target ${fmtMmAuto(top)}`, tone: "" as Tone };

  const feed = !i.referenced.feed ? { text: `feed not homed · target ${fmtMmAuto(cav)}`, tone: "warn" as Tone }
    : i.pos.feed == null ? { text: "feed position unknown", tone: "warn" as Tone }
    : { text: `feed at ${fmtMmAuto(i.pos.feed)} · target ${fmtMmAuto(cav)}`,
        tone: (i.budget.tone === "bad" ? "bad" : cav != null && near(i.pos.feed, cav) ? "ok" : "") as Tone };

  const n = get(i.s, "n_thick_precoats");
  const level = { text: `${n ?? "—"} × ${fmtMmAuto(get(i.s, "thick_feed_mm"))} feed`, tone: "" as Tone };

  const st = i.prime?.state ?? null;
  const finish: { text: string; tone: Tone } =
    st === "ready" ? { text: "captured for this plan ✓", tone: "ok" }
    : st === "other_plan" ? { text: "primed for another plan", tone: "warn" }
    : st === "used" ? { text: "used by a print — prime again", tone: "warn" }
    : st === "none" ? { text: "not captured yet", tone: "" }
    : { text: "can't verify the primed bed", tone: "warn" };

  const rc = recoaterClear({ start: get(i.s, "level_recoat_start_mm"), pos: i.pos.recoater, referenced: i.referenced.recoater });
  return [amount, build, feed, { text: rc.text, tone: rc.tone }, level, finish];
}

/** The automatic routine (RUN PRIMING) in the order compile_priming_setup runs it, with the
 *  operator's current targets. It pauses once for the powder and never homes the pistons. */
export function autoPhases(s: Record<string, number> | null): { text: string; pause: boolean }[] {
  const mm = (k: string) => fmtMmAuto(get(s, k));
  return [
    { text: `Build piston to the top (${mm("part_top_mm")})${(get(s, "settle_drop_mm") ?? 0) > 0 ? `, then down ${mm("settle_drop_mm")} to settle` : ""}`, pause: false },
    { text: `Feed piston up to flush, then down to the cavity depth (${mm("feed_cavity_mm")})`, pause: false },
    { text: `Recoater to the start (${mm("level_recoat_start_mm")})`, pause: false },
    { text: "Pause — pour powder until the cavity is full and level, then Resume", pause: true },
    { text: `${get(s, "n_thick_precoats") ?? "—"} thick precoats: recoater to ${mm("level_recoat_start_mm")} → feed up ${mm("thick_feed_mm")} → spread to ${mm("level_recoat_end_mm")}`, pause: false },
    { text: "Done — capture the primed bed", pause: false },
  ];
}
