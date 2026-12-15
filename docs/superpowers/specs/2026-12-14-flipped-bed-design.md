# Flipped bed layout — design (prototype, phase A)

Date: 2026-12-14. Status: APPROVED by Matt 2026-12-14 with the changes below folded in.

## Intent

Today the printhead homes at the LEFT (printhead axis 5 mm), over the feed piston, and every printing
layer jets 5 → 900 mm across the feed AND the build, then returns. That long, fast travel shakes ink
out of the nozzles, forces slow printhead speeds, and the drips pull powder onto the nozzle plate
(run 20261214_233917_GREYSLAB_L7x1: nozzles quit progressively mid-pass by printing layer 7).

Flip the roles in software: the LEFT cylinder (today's feed, motor 2) becomes the build; the MIDDLE
cylinder (today's build, motor 1) becomes the feed. The recoater spreads RIGHT → LEFT (feed → build);
the printhead jets only over the left cylinder, next to its home, and returns — a much shorter pass.

## Goals / non-goals / anti-goals

- Goal: one switch, `bed_layout: "standard" | "flipped"`, that changes the print and priming
  sequences. Standard stays byte-identical (every existing pinned test unchanged).
- Goal: prove a flipped layer on the simulator, then on paper, then in powder, before phase B.
- Non-goal (phase B, later): relabelling every page, machine diagram, quick actions, run charts.
- Anti-goal: anything that can change the standard layout's motion, or a flipped print that starts
  with an unmeasured position.

## Facts this rests on (Matt, 2026-12-14)

- Overflow past the left cylinder already has a catch.
- The science camera leads the blade when the recoater moves right → left (it is LEFT of the blade).
- The two cylinders are identical (bore, piston fit/seal, build plate) — but usable travel differs
  (safety spill depth 72 mm motor 1, 80 mm motor 2), so travel limits follow the physical cylinder.
- The printhead homes far left of the left cylinder: room to run up, and the PD can be moved. The
  head keeps jetting AWAY from home, as today.
- Matt is fine jetting on a plane one layer lower (avoids an up-move and its backlash).
- The blade is symmetric.
- Heater probably not needed (IPA flashes off), but it MUST still work in flipped: it rides the
  recoater, so flipped gets its own sweep positions over the left cylinder.
- Piston max travel values swap with the roles (mechanical attachment difference).
- The gantries can't crash (end stops on every axis), so the recoater's return and the jet overlap.
- Camera travel moves run at the recoater's speed LIMIT (near max) to keep interlayer time short.

Code facts: recoater homes RIGHT (axis 4, 5 mm); a printing spread runs 950 → `recoater_home_mm` (5)
(precoats stop at 350); captures at 462 over the build; printhead homes LEFT (axis 3, 5 mm), jets to 900. Roles are hard-wired as `PART = 1`,
`FEED = 2` in `control/print_settings.py`, `priming.py`, `print_controller._part_position`,
`feed_budget.live_feed_available_mm`, `recording/recorder.py` (layer accuracy reads `pos_1`).

## Approaches (chosen: A, built so B follows the same switch)

- **A. Prototype in the print + priming sequences (chosen).** Role/geometry indirection inside the
  compilers and the few backend readers of axis 1/2; UI labels wait.
- B. Whole console at once — cleaner end state, much more before the first test; follows A.
- C. Swap drives in the MachineMotion config — least code, but direction/positions still change in
  software and switching back means editing the controller.

## Design

### Setting and roles

`PrintSettings.bed_layout: str = "standard"` (bounded to the two values). Helper
`roles(plan) -> (build_axis, feed_axis)`: standard (1, 2), flipped (2, 1). Every compiled build
move uses `build_axis`, every feed move `feed_axis`. `build_piston_max_mm` / `feed_piston_max_mm`
keep meaning the ROLE (build / feed), so they follow the axis.

### Flipped geometry (new settings, flipped only, measured by jogging)

| Setting | Axis | Meaning |
|---|---|---|
| `flip_spread_start_mm` | recoater | right of the (new) feed, where each spread starts |
| `flip_spread_end_mm` | recoater | past the left cylinder, where the spread ends (overflow catch) |
| `flip_capture_mm` | recoater | camera over the left cylinder |
| `flip_printhead_end_mm` | printhead | past the left cylinder's far edge, end of the jet pass |
| `flip_heater_start_mm` | recoater | heater sweep start over the left cylinder |
| `flip_heater_end_mm` | recoater | heater sweep end over the left cylinder |

All default to `None`. In flipped, `validate` refuses START until the first four are set (the
heater pair only when the heater is on) (no invented
positions). Standard ignores them.

### Flipped per-layer sequence (printing)

The build's drop for the NEXT layer happens right after the spread, so the recoater's return clears
the fresh layer by one layer thickness and the head jets on that plane (one layer below the blade
plane). Still exactly one downstroke per layer. Before the first spread there is one initial drop.

1. `layer_start`. Capture (if on, not the first printing layer): recoater (home, right) →
   `flip_capture_mm` at the recoater speed LIMIT, settle, capture `post_jet` of the PREVIOUS printing layer, await the still.
   No powder is in front of the blade yet (the feed hasn't risen), so the camera-to-blade distance
   doesn't matter.
2. Optional feed backlash preload, recoater → `flip_spread_start_mm` (right of the feed).
3. Feed up on `feed_axis` (+ preload), settle dwell.
4. Spread right → left to `flip_spread_end_mm` (overflow catch).
5. Build drop on `build_axis` by the next layer's thickness (same seat/backlash/absolute rules as today;
   for the last layer, one more layer thickness so the return still clears).
6. Optional `flip_reseat_before_jet` (default OFF, backlash): absolute re-seat UP to the layer plane.
7. Recoater → `recoater_home_mm` (right) issued together with the jet passes (one wait covers both,
   like the old spread ‖ jet): `_jet_passes` exactly as today (purge/spit, Meteor trigger/confirm)
   but ending at `flip_printhead_end_mm`; return home.
8. Heater (if on): recoater → `flip_heater_start_mm`, heater on, slow sweep → `flip_heater_end_mm`,
   heater off — today's heater block with flipped positions; pre-heater drop/re-seat as today.
9. No feed clearance (the printhead never crosses the feed).
10. After the last printing layer: recoater → `flip_capture_mm`, capture its `post_jet`.

Thin precoats/postcoat: steps 2–6 (no capture, no jet).

### Printhead stops in flipped

The jet still runs away from home: `printhead_start_mm`/purge/PD park stay as they are physically;
`flip_printhead_end_mm` replaces `printhead_end_mm`, and `printhead_multipass_return_mm` /
force-PD park are validated against it (each must be < `flip_printhead_end_mm`, the park check
included). Image X placement is stored per layout (the left cylinder needs its own pd_to_edge, or
the physical PD is moved) — a flipped print refuses START until the flipped placement is set when
placement auto is on.

### Calibration and captures

Flipped captures are stored raw and marked uncalibrated (no registered copy, no dimensional result)
until a calibration fitted at `flip_capture_mm` exists.

### Placement (next spec, before any flipped powder print)

One-click ruler calibration (Settings › Calibration › Placement): generate a ruler job (numbered
ticks wider than the cylinder), queue it on Meteor (path map), print it on the cylinder, the operator
taps the tick nearest the cylinder centre, the console sets the placement — stored per layout. Own
spec: job generation, Meteor queueing, pick screen.

### Flipped priming

Build (`build_axis`) up to `part_top_mm` + settle drop; feed (`feed_axis`) up to 0 then down to the
cavity; recoater → `flip_spread_start_mm`; hold for powder; N × (recoater → start, feed up, spread
→ `flip_spread_end_mm`). Priming's start/end come from the plan's flip settings when flipped.

### Backend readers that must follow the role in phase A (wrong data otherwise)

- `print_controller._part_position` (absolute-seat zero) → `build_axis`.
- `feed_budget.live_feed_available_mm` gains the plan (or feed axis) → `feed_axis`.
- Recorder: pass the existing `part_axis` parameter (`recording/recorder.py`) = build axis.
- Primed capture (`api/app.py` capture_primed, reads "1"/"2" as part/feed) → by role; the primed
  fingerprint includes `bed_layout` (a bed primed standard is not ready for flipped).
- `compile_priming_setup` gains the plan (layout + flip positions) — new plumbing.
- Piston travel: `build_piston_max_mm` / `feed_piston_max_mm` / `part_max_mm` checks use the
  physical cylinder now in that role.

### Separate request (both layouts, own spec)

Matt: "the ability to drop the cylinder even more after jetting so we don't tear the part out of the
bed." Spec it separately once the motion is pinned down (how much, when it is recovered).

### Frontend in phase A

Mirror `compilePrint` (parity tests), add the five settings to Routine parameters under a
"Bed layout" group, and a FLIPPED badge on the Print page so it is never on by accident. Labels
elsewhere still say build/feed by motor until phase B.

## Verification

- Red-green tests: flipped sequence order (build axis 2 drops first, spread start < capture < end
  direction, jet ends at `flip_printhead_end_mm`, no heater, capture lags one layer + final capture),
  validation refuses unmeasured flip positions, standard byte-identical (existing tests), priming
  flipped order, controller/feed-budget/recorder role reads, frontend parity.
- Simulator run end to end; then a paper-mode flipped pass; then a short powder print.

## Left to the builder

Exact labels/copy; whether flip settings live under Routine parameters or Settings › Machine.
