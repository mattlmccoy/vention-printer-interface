# Ruler placement calibration — design

Date: 2026-12-14 · Status: approved by Matt (approach A, mockups `docs/superpowers/mockups/ruler-placement/`)

## Intent

Matt wants a one-click calibration that finds where jobs land in the build cylinder, without the
"Image X" language he finds meaningless. The console prints a numbered ruler on paper taped over
the cylinder; he taps the number in the middle of the cylinder (optionally both edges); the console
saves the placement. One saved placement per bed layout (`standard`, `flipped`).

**Goals:** one button in Settings › Calibration › Placement; a nominal paper print (only the
printhead moves); plain-language result; per-layout storage; American English everywhere.
**Non-goals:** camera-read rulers, Y (across-the-head) placement, config sharing across machines
(a separate project, brainstormed next).
**Anti-goals:** changing the operator's saved print settings; leaving Meteor's Image X or the
selected job changed after the calibration; printing anything that moves pistons/recoater.

## Approaches

- **A (picked):** the backend runs the ruler as a normal paper print: write a ruler job (like the
  nozzle-check ladder), set a known Image X, start it through the same start path with a one-run
  copy of the plan (paper mode, 1 layer, 1 pass). The pick is saved with the existing
  `from_reference` / `edge_from_reference` math.
- B: the page toggles paper mode in the saved settings, selects the job, presses Start, toggles
  back. Rejected: a failed start or closed tab leaves paper mode on for the next real print.
- C: a separate mini routine (home, arm Meteor, one pass). Rejected: duplicates paper mode, no run
  record, not a "nominal job".

## Existing facts this builds on (cited)

- `control/placement.py`: Image X (true mm) = `origin_to_edge + part_x`; `from_reference(image_x,
  measured_part_x, scale_ppm)` → `pd_to_edge_mm` (PD sensor); `edge_from_reference(park, image_x,
  measured_part_x, scale_ppm)` → `edge_gantry_mm` (software PD). `plan_for_job` gives
  `origin_to_edge_mm` per trigger mode. Geometry is stored in `.calibrations/bed_geometry.json`.
- `api/placement_routes.py`: `set_image_x(x)` sets and reads back Meteor's `ImagePositions` X
  (keeps Y). `apply_for_print()` sets Image X at print start when auto placement is on.
- `analysis/nozzle_ladder.py::write_ladder_job`: writes `<ts>_<NAME>/` with `<NAME>_Page1_Clr1.tif`
  (4 bpp, 8 grey levels, level 7 = full ink, 720 dpi) + `job_info.json` into the first jobs root.
- `control/print_settings.py::_compile_paper`: paper mode homes the printhead, `meteor_arm` (queues
  `app.state.job`), jet passes per printing layer, `meteor_end`, homes. No other axis moves.
- `api/app.py::print_start`: checks (not running, armed, `validate`, pages-per-layer), auto
  placement, opens the auto-log run with `print_settings` + `job_folder` metadata, starts.
- Bed layout: `PrintSettings.bed_layout` lands with `feat/flipped-bed`; until then read it with
  `getattr(plan, "bed_layout", "standard")`. Do not edit `print_settings.py` / `priming.py`.

## Design

### Ruler job (`control/ruler.py`, new)

- Values −80…+80 mm, 5 mm margin each side → page 177 mm along the scan (12 mm right margin so "+80" fits). Column of value `v`:
  `round((v + 85) * dpi / 25.4)`. Page 60 mm across the head (fits the 70.6 mm swath).
- 1 mm ticks (3 mm long) along the top and bottom edges, 5 mm ticks 6 mm long, 10 mm lines the full
  page height (so an edge can be read wherever the cylinder is widest). Lines 3 px wide. Numbers
  every 10 mm ("+10", "−10", "0") at top, middle and bottom, ~4 mm tall, drawn with Pillow's
  scalable default font (`ImageFont.load_default(size=…)`, Pillow ≥ 10.1).
- `write_ruler_job(root)` → job folder `<ts>_PLACEMENTRULER/` with the TIFF, `job_info.json`
  (`kind: "placement_ruler"`, layer_count 1, bbox), and `ruler.json` (dpi, zero offset mm, values).
- Pure helpers: `ruler_image_x_true(origin_to_edge, dia)` = `origin_to_edge + dia/2 − 85` (puts 0 at
  the predicted center); `measured_part_x(dia, value)` = `dia/2 − (value + 85)` (where the image's
  leading edge landed, given the tick at the cylinder center).
- Assumes page column 0 is printed first and the scan runs toward +gantry = the operator's right
  (the same assumption `plan_for_job` makes for sliced pages). **Unverified on hardware**; the first
  paper print confirms it (numbers must read normally, −80 on the left).

### Per-layout storage (`control/placement.py`)

- `load_geometry(folder, layout="standard")` / `save_geometry(folder, *, layout="standard", ...)` /
  `geometry_history(folder, limit, layout="standard")`. Standard keeps `bed_geometry.json` and
  `bed_geometry_history.jsonl` (existing data stays valid); flipped uses `bed_geometry_flipped.json`
  and `bed_geometry_flipped_history.jsonl`. Unknown layouts → `PlacementError`.
- The placement router reads the layout from the plan; every load/save (GET, geometry, apply at
  print start, settings) uses it. GET adds `layout` and `layouts: {standard, flipped}` →
  `{calibrated, source, saved_at}` for the Settings card.

### Ruler print + finish (`api/placement_routes.py` + a start hook from `app.py`)

- `app.py`: extract the body of `print_start` into `_start_print(plan, body, *, placed_fn)` so the
  ruler can start with an override plan and its own placement; `print_start` behavior unchanged.
- `POST /api/placement/ruler/print`: refuse (409, plain words) if a print is running, Meteor isn't
  enabled, or `meteor_control` is off. Write the ruler job. Image X true = `ruler_image_x_true` when
  the current layout is calibrated (`predicted: true`), else Meteor's current Image X
  (`predicted: false`, 0 is then wherever it lands). Refuse if Image X ≤ 0. Remember Meteor's Image
  X before and the selected job, in `.calibrations/ruler_pending.json` with the folder, layout,
  trigger, park, scale, Image X (meteor + true), predicted. Set Image X, select the ruler job
  (`app.state.job`, without the settings patch `select_job` does), start with
  `replace(plan, paper_mode=True, n_jet_passes=1, return_pass_jetting=False,
  printing=replace(plan.printing, n_layers=1))`. The run's metadata records `placement:
  {ruler: …}`. On a start failure: restore Image X and the job, delete the pending file, re-raise.
- `POST /api/placement/ruler/finish {value_mm: float | null, picks: str}`: value given → saves the
  current layout's geometry from `measured_part_x(dia, value)` with `from_reference` (sensor) or
  `edge_from_reference` (software), source `"ruler: <picks>"`. Then (save or cancel) restores
  Meteor's previous Image X and the previously selected job, deletes the pending file. 409 while
  printing. The saved key and the "other" key follow `post_geometry` (other set to None).
- GET `/api/placement` includes `ruler` (the pending state or null) so the pick screen survives a
  reload.

### Pick logic (`frontend/src/lib/ruler.ts`, pure, node:test)

`resolvePick({middle, left, right}, diameter)`:
- both edges: `mid = (left + right) / 2`, `width = right − left`, `widthOk = |width − dia| ≤ 2`.
  - no middle, or `|mid − middle| ≤ 2` → value = mid, source "edges".
  - else `needsChoice`, `recommend = widthOk ? "edges" : "middle"`.
- one edge only: ignored. Middle only → value = middle.
- `landsText(value, predicted)`: predicted and value > 0 → "Jobs land N mm left of center"
  (saving moves them right); < 0 → "right of center"; 0 → "Jobs land in the center". Not
  predicted → "Saving sets the placement from this ruler". (Corrects the mockup, which said
  "right" for +3: a +3 tick at the center means 0, the predicted center, is 3 mm left of it.)

### UI (`PlacementCalibration.tsx`, mockups s1–s5)

- Card: one sentence, both layouts' status (current one marked "in use"), **Print ruler**. Old
  jog / correct-after-test / type-in methods move under "Other ways".
- Step 1 Paper: tape picture + text, checklist (armed, Meteor connected, layout), **Paper's down ·
  print the ruler**, Cancel.
- Step 2 Read the ruler: segmented Middle / Left edge / Right edge, an SVG ruler identical to the
  paper (−80…+80, 1/5/10 mm ticks), tap = nearest 1 mm tick, ◀ ▶ nudge 1 mm; result box per
  `resolvePick`; **Save for the <layout> bed**, **Print another ruler**, Cancel. While the pass is
  still printing, taps are allowed but Save waits for the print to finish.
- American English in every string touched; fix "centre"/"centred" display text in the placement
  screens and backend messages (JSON keys like `centred` stay for compatibility).

## Left to the builder

Glyph sizes and line weights; exact copy; whether the pending ruler shows a link to its run.

## Verification

Red-green TDD: `tests/test_ruler.py` (layout columns, TIFF levels/size, job_info, Image X math,
per-layout geometry files, routes with the simulator + fake Meteor: print → pending → finish saves
+ restores). `src/lib/ruler.test.ts` for `resolvePick`/`landsText`. Browser check of the whole flow
on `vpi-serve --backend simulated` with the fake Meteor. Hardware: Matt's first paper print.
