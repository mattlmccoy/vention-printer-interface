# Flipped Bed Layout (phase A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `bed_layout: "standard" | "flipped"` switch that makes motor 2 the build and motor 1 the feed, spreads right→left, and jets only over the left cylinder — with the standard layout's compiled motion byte-identical.

**Architecture:** Roles become a function of the plan (`roles(plan) -> (build_axis, feed_axis)`); `compile_print` and `compile_priming_setup` keep their structure and dispatch only the per-layer body on the layout; the four backend readers of axis 1/2 take the role. The frontend mirrors `compilePrint` (parity tests) and adds the settings + a FLIPPED badge.

**Tech Stack:** Python 3.12 / FastAPI / pytest (backend), React 18 + TS / node:test (frontend).

**Spec:** `docs/superpowers/specs/2026-12-14-flipped-bed-design.md`

## Global Constraints

- Standard layout: every existing test passes unchanged; a plan whose `flip_*` fields are set but `bed_layout == "standard"` compiles to exactly the same steps as one without them.
- `plan_fingerprint` is unchanged for standard plans (existing primed beds must stay "ready"); flipped adds `bed_layout` to the hashed blob.
- Every build move in flipped is downstroke-only unless `flip_reseat_before_jet` is on.
- Flipped refuses START (`validate`) until `flip_spread_start_mm`, `flip_spread_end_mm`, `flip_capture_mm`, `flip_printhead_end_mm` are set; plus `flip_heater_start_mm`/`flip_heater_end_mm` when `heater_enabled`.
- Piston max values swap with the roles: in flipped, the build-role limit is `feed_piston_max_mm` (motor 2's cylinder) and the feed-role limit is `build_piston_max_mm`.
- Camera travel moves request `CAMERA_TRAVEL_SPEED = 400.0` (the recoater hard cap); the controller clamps to the operator's limit (`controller.set_max_speed` → `limits.clamp_speed`). Restore `ph.recoater_speed` before the spread.
- Red-green TDD for every task; gates: `uv run pytest -q -p no:warnings -o addopts=""`, `uv run ruff check .`, `uv run mypy vention_printer_interface`, `npx tsc`/`./node_modules/.bin/tsc -p tsconfig.json --noEmit`, `node --experimental-strip-types --test src/lib/*.test.ts`, vite build.
- Public repo: no real job text, no Windows user paths in fixtures/docs.

## Review Focus

1. A standard-layout primed bed captured before the update stays `ready` after it (fingerprint) — test in Task 1.
2. Flipped + feed running dry: the refill hold lowers `feed_axis` (motor 1), not motor 2 — test in Task 2.
3. Flipped + `return_pass_jetting` / multipass / force-PD park use `flip_printhead_end_mm`, never 900 — tests in Tasks 1 (validate) and 2 (compile).
4. Absolute layer seat in flipped zeroes on motor 2 (controller part zero) — test in Task 4.
5. Live feed budget in flipped reads motor 1's position — test in Task 4.

---

### Task 1: Layout settings, roles and validation

**Files:**
- Modify: `backend/vention_printer_interface/control/print_settings.py` (PrintSettings fields, `bounded`, `validate`)
- Modify: `backend/vention_printer_interface/control/primed_state.py` (`plan_fingerprint`)
- Test: `backend/tests/test_flipped_bed.py` (new)

**Interfaces:**
- Produces: `PrintSettings.bed_layout: str = "standard"`, `flip_spread_start_mm`, `flip_spread_end_mm`, `flip_capture_mm`, `flip_printhead_end_mm`, `flip_heater_start_mm`, `flip_heater_end_mm: float | None = None`, `flip_reseat_before_jet: bool = False`; `BED_LAYOUTS = ("standard", "flipped")`; `roles(plan: PrintSettings) -> tuple[int, int]` (build_axis, feed_axis); `role_max_mm(plan, role: str) -> float` ("build"|"feed"); `CAMERA_TRAVEL_SPEED = 400.0`.

- [ ] **Step 1: Write the failing tests** in `test_flipped_bed.py`:
  - `test_roles_follow_the_layout`: standard → `(1, 2)`; flipped → `(2, 1)`.
  - `test_piston_max_swaps_with_roles`: plan with `build_piston_max_mm=72, feed_piston_max_mm=80`; standard `role_max_mm(p,"build")==72`; flipped `==80`, `role_max_mm(p,"feed")==72`.
  - `test_flipped_refuses_start_until_positions_are_measured`: flipped with all `flip_*` None → `validate()` has one reason naming each of the 4 required fields; set them (start 250, end 960, capture 860, printhead end 400) → no flip reason.
  - `test_flipped_heater_needs_its_sweep_positions`: flipped + 4 set + `heater_enabled=True` → reason naming `flip_heater_start_mm`; set 820/900 → none.
  - `test_flipped_printhead_stops_must_be_before_the_jet_end`: flipped, `meteor_trigger="force_pd"`, `pd_park_mm=450`, `flip_printhead_end_mm=400` → reason; `printhead_multipass_return_mm=450` with `n_jet_passes=2` → reason.
  - `test_bounded_keeps_layout_and_rejects_unknown`: `bounded({"bed_layout": "flipped"})` → flipped; `"sideways"` → standard; flip positions clamped to recoater/printhead travel.
  - `test_standard_fingerprint_unchanged_and_flipped_differs`: `plan_fingerprint(PrintSettings())` equals the value computed by today's formula (hard-code the hex captured by running main's `plan_fingerprint(PrintSettings())` before editing); flipped plan's fingerprint differs.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_flipped_bed.py -p no:warnings -o addopts=""` — Expected: FAIL (AttributeError / ImportError).
- [ ] **Step 3: Implement** fields, `roles`, `role_max_mm`, bounded (layout must be in `BED_LAYOUTS` else standard; flip recoater positions `clamp_position(RECOATER, …)`, printhead `clamp_position(PRINTHEAD, …)`, None stays None), validate additions (flipped only; reuse existing park check with the effective end = `flip_printhead_end_mm` when flipped), fingerprint adds `"layout": "flipped"` to the blob only when flipped. Existing build-depth checks use `role_max_mm(self, "build")`.
- [ ] **Step 4: Run** the new file + `tests/test_print_settings.py tests/test_primed_state.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(flipped): layout setting, roles and validation`.

### Task 2: Flipped print sequence

**Files:**
- Modify: `backend/vention_printer_interface/control/print_settings.py` (`compile_print` per-layer body dispatch; `_jet_passes` unchanged)
- Test: `backend/tests/test_flipped_bed.py`

**Interfaces:**
- Consumes: Task 1 `roles`, flip fields, `CAMERA_TRAVEL_SPEED`.
- Produces: `compile_print(plan, feed_start_mm=None)` — unchanged signature; flipped plans emit the spec's sequence. Jet/heater reuse existing code via `dataclasses.replace(plan, printhead_end_mm=plan.flip_printhead_end_mm)` and `replace(plan, heater_start_mm=…, heater_end_mm=…)`.

Flipped printing layer (spec §"Flipped per-layer sequence"), with B = build axis 2, F = feed axis 1, R = recoater:
`layer_start` → [captures on and not first printing layer: set_speed R 400, move_abs R flip_capture, wait, settle dwell, mark capture:post_jet (previous print_layer), await_capture, set_speed R ph.recoater_speed] → [preload: move_rel F +preload, wait] → move_abs R flip_spread_start, wait → move_rel F −(feed+preload+lowered), wait, settle dwell → move_abs R flip_spread_end, wait → build drop on B for the NEXT layer (existing seat/backlash code with axis B; the last drop phase layer drops its own thickness again so the return clears) → [flip_reseat_before_jet: seat_part B to the layer plane, wait] → move_abs R recoater_home (no wait) → jet passes (flipped end) → [heater block with flip positions] → `layer_end`. After the last printing layer: set_speed R 400, move_abs R flip_capture, wait, capture:post_jet (last print_layer), await_capture. Precoat/postcoat layers: same without capture/jet/heater; recoater → recoater_home, wait. Drop accounting (all drop phases, thin precoat → printing): the space layer k spreads into was opened by the previous layer's post-spread drop; the very first drop-phase layer gets one initial drop (its own thickness) right after `layer_start`, before its spread. Absolute seats target the cumulative height. No feed clearance in flipped. Refill hold lowers F.

- [ ] **Step 1: Write the failing tests** (plan helper `flipped_plan()` = default + flipped + positions 250/960/860/400, heater off, captures off, thin 0, printing 2 layers):
  - `test_flipped_moves_the_build_on_motor_2_and_feeds_motor_1`: every PART-role move_rel/seat_part has axis 2; every feed advance (negative move_rel) has axis 1; no move on axis 1 is positive except preload/refill.
  - `test_flipped_layer_order`: within printing layer 2, indices satisfy recoater→250 < feed up < recoater→960 < build drop < recoater→home < first printhead move; the recoater→home and printhead→400 are adjacent (no wait between).
  - `test_flipped_jet_ends_past_the_left_cylinder`: no `move_abs PRINTHEAD 900`; jet `move_abs PRINTHEAD 400` present per layer; with `return_pass_jetting=True, meteor_control=True, n_jet_passes=2` still no 900.
  - `test_flipped_build_moves_are_downstroke_only`: all build-axis relative moves > 0 (and absolute seats non-decreasing) with `flip_reseat_before_jet=False`.
  - `test_flipped_total_descent_is_every_layer_plus_one`: thin 2×0.2 + printing 3×0.1 → build-axis net descent == 0.7 + 0.1 (the last layer's extra clearance drop); the first drop precedes the first spread.
  - `test_flipped_captures_lag_one_layer_and_finish_with_the_last`: captures on (`capture_stages_enabled=("post_jet",)`), 3 printing layers → capture marks carry print_layer 1, 2, 3; the mark for print_layer k occurs inside absolute layer k+1 before its feed-up, the last after the final layer; each capture preceded by `set_speed RECOATER 400.0` and followed (before the spread) by `set_speed RECOATER <ph.recoater_speed>`.
  - `test_flipped_heater_sweeps_the_left_cylinder`: heater on + 820/900 → `move_abs RECOATER 820`, heater on, `move_abs RECOATER 900`, heater off; no 425/600.
  - `test_flipped_refill_lowers_the_feed_on_motor_1`: `feed_end_mm=1.0`, feed 0.4, 5 layers → the refill `move_abs` is axis 1 to `role_max_mm(plan,"feed")`.
  - `test_standard_ignores_flip_fields`: default plan vs default plan with all flip fields set (standard) → identical `[(kind, axis, value, label)]` lists.
- [ ] **Step 2: Run** the file — Expected: FAIL (flipped compiles as standard).
- [ ] **Step 3: Implement** the dispatch in `compile_print`; keep the standard body textually untouched (move it under `if layout == "standard":` only if that does not change emitted steps — the standard-equality test and all existing tests pin it).
- [ ] **Step 4: Run** `tests/test_flipped_bed.py tests/test_print_settings.py tests/test_feed_budget.py tests/test_capture_wait.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(flipped): flipped print sequence`.

### Task 3: Flipped priming

**Files:**
- Modify: `backend/vention_printer_interface/control/priming.py` (`compile_priming_setup(s, limits, plan: PrintSettings | None = None)`)
- Modify: `backend/vention_printer_interface/api/app.py:1495, 2535` (pass `app.state.print_settings`)
- Test: `backend/tests/test_flipped_bed.py`

- [ ] **Step 1: Failing tests**: `test_flipped_priming_raises_motor_2_and_feeds_from_motor_1` — with a flipped plan: first build move is `move_abs 2 part_top`, settle drop on axis 2, feed cavity moves on axis 1, recoater start = `flip_spread_start_mm`, spread end = `flip_spread_end_mm`; `test_priming_without_plan_is_unchanged` — `compile_priming_setup(s, limits)` equals `compile_priming_setup(s, limits, PrintSettings())`.
- [ ] **Step 2: Run** — Expected: FAIL (unexpected keyword / axis 1).
- [ ] **Step 3: Implement**: when `plan` is flipped, use `roles(plan)` and the flip spread positions in place of `level_recoat_start_mm`/`level_recoat_end_mm`.
- [ ] **Step 4: Run** `tests/test_flipped_bed.py tests/test_priming.py` — PASS.
- [ ] **Step 5: Commit** `feat(flipped): priming follows the layout`.

### Task 4: Role readers (seat zero, feed budget, recorder, primed capture)

**Files:**
- Modify: `control/print_controller.py:154` (`_part_position` uses `roles(self.plan)[0]` when a plan is loaded, else PART)
- Modify: `control/feed_budget.py:68` (`live_feed_available_mm(snapshot, feed_axis: int = FEED)`); `api/app.py:1989, 2011` pass `roles(plan)[1]`
- Modify: `recording/recorder.py:281` (`_write_layer_accuracy` reads the run's `metadata.json` plan `bed_layout`; flipped → `part_axis=2`)
- Modify: `api/app.py:2548` (`capture_primed`: `part_mm=positions[str(build_axis)]`, `feed_mm=positions[str(feed_axis)]`)
- Test: `backend/tests/test_flipped_bed.py`, existing `test_print_controller.py` / `test_feed_budget.py` / recorder tests

- [ ] **Step 1: Failing tests**: `test_flipped_seat_zero_reads_motor_2` (controller with flipped plan and telemetry positions {"1": 10, "2": 3} → part zero 3); `test_live_feed_reads_the_feed_axis` (`live_feed_available_mm(snap, feed_axis=1)` with referenced {"1": 40, "2": 5} → 40); `test_flipped_layer_accuracy_uses_motor_2` (write a tiny run dir with metadata plan flipped, telemetry pos_1 flat and pos_2 descending → rows measured from pos_2); `test_primed_capture_by_role` (API: flipped plan, positions {"1": 30, "2": 2} → primed part 2, feed 30).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** as listed.
- [ ] **Step 4: Run** the new tests + `tests/test_print_controller.py tests/test_feed_budget.py tests/test_api_feed_budget.py` + recorder tests — PASS.
- [ ] **Step 5: Commit** `feat(flipped): readers follow the build/feed roles`.

### Task 5: Frontend mirror, settings and badge

**Files:**
- Modify: `frontend/src/lib/print_settings.ts` (type fields, defaults, `roles`, `compilePrint` flipped body, `validate` flip reasons)
- Modify: `frontend/src/components/RoutinePanel.tsx` (a "bed layout" group: standard/flipped toggle, 6 positions, re-seat toggle)
- Modify: `frontend/src/components/views/PrintConfigurator.tsx` (FLIPPED badge beside the powder line / title when flipped)
- Test: `frontend/src/lib/print_settings.test.ts`

- [ ] **Step 1: Failing tests** mirroring Task 2's order/jet-end/heater/capture tests on `compilePrint` plus `validate` refusing unmeasured flip positions, and `compilePrint(standard with flip fields) deepEqual compilePrint(standard)`.
- [ ] **Step 2: Run** `node --experimental-strip-types --test src/lib/print_settings.test.ts` — FAIL.
- [ ] **Step 3: Implement**; the badge reads "FLIPPED BED — build on motor 2" in warning tone.
- [ ] **Step 4: Run** all lib tests + tsc + build — PASS.
- [ ] **Step 5: Browser check** on the simulator (`vpi-fc-sim`/`vpi-fc-ui` pattern on a new port pair): set flipped + positions via the panel, Print page shows the badge, timeline shows recoater→250, feed up, →960, build drop on motor 2. Screenshot.
- [ ] **Step 6: Commit** `feat(flipped): console settings, badge and compile mirror`.

### Task 6: Simulator run, release

- [ ] **Step 1:** On the simulated operator: PUT a flipped plan (2 printing layers, captures off), start a print with `accept_feed_risk`/`accept_prime_risk`, wait for `print_done`; read the run's layer_accuracy (motor 2) and telemetry (motor 2 descends, motor 1 rises). Expected: done, no fault.
- [ ] **Step 2:** Version 0.53.0 (`__init__.py`, `pyproject.toml` line 3, `uv.lock` vpi entry), CHANGELOG + `changelog.ts` entry ("Flipped bed layout (prototype): …; off by default").
- [ ] **Step 3:** All gates (Global Constraints), each exit code read. Commit, push, PR.
