# Ruler Placement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Settings › Calibration › Placement › Print ruler: a paper-mode ruler print, a tap on the
tick in the cylinder's middle (optionally both edges), and a per-bed-layout saved placement.

**Architecture:** `control/ruler.py` makes the ruler job and holds the ruler math; `placement.py`
gains a `layout` key on its geometry store; the placement router gains `ruler/print` and
`ruler/finish`, starting the print through a hook extracted from `app.py::print_start`. Frontend:
pure `lib/ruler.ts` (pick resolution, copy) + a rebuilt `PlacementCalibration.tsx`.

**Tech Stack:** Python 3.12, FastAPI, Pillow ≥ 10.1, numpy, pytest · React 18 + TS, node:test.

**Spec:** `docs/superpowers/specs/2026-12-14-ruler-placement-design.md`

## Global Constraints

- Do not edit `control/print_settings.py` or `control/priming.py` (owned by `feat/flipped-bed`);
  read the layout as `getattr(plan, "bed_layout", "standard")`.
- Ruler: values −80…+80 mm, zero offset 85 mm (5 mm margin), 170 × 60 mm page, 720 dpi, 4 bpp,
  8 grey levels (ink = 7). Agreement threshold 2 mm; width tolerance 2 mm.
- American English in every string written (center, gray, color). JSON key `centred` unchanged.
- Public repo: no real job names / Windows user paths in fixtures or docs.
- Version 0.54.0 (next free minor; main took 0.53.0 meanwhile) in `backend/pyproject.toml`, `__init__.__version__` if present,
  CHANGELOG.md, `frontend/src/lib/changelog.ts`.
- Gates: `uv run pytest -q -p no:warnings -o addopts=""`, `uv run ruff check .`,
  `uv run mypy vention_printer_interface`, `./node_modules/.bin/tsc -p tsconfig.json --noEmit`,
  `node --experimental-strip-types --test src/lib/*.test.ts`,
  `VITE_BASE=/vention-printer-interface/ npm run build`. Read each exit code.

## Review Focus

1. Ruler start fails after Image X was set (not armed, invalid settings) → Meteor's Image X and the
   selected job are restored, no pending file left. Test in Task 3.
2. A pending ruler survives a page reload: GET `/api/placement` returns `ruler`. Test in Task 3.
3. Finish while the ruler print is still running → 409, nothing saved. Test in Task 3.
4. Flipped layout saves to the flipped file and leaves the standard calibration untouched. Test in
   Task 2 (store) and Task 3 (route with `plan.bed_layout = "flipped"` via a stand-in plan object).
5. Uncalibrated layout → ruler uses Meteor's current Image X (`predicted: false`) and the copy
   doesn't claim a left/right shift. Tests in Task 3 and Task 4.

---

### Task 1: Ruler job + math (`control/ruler.py`)

**Files:** Create `backend/vention_printer_interface/control/ruler.py`; Test
`backend/tests/test_ruler.py`; Modify `backend/pyproject.toml` (`pillow>=10.1`).

**Interfaces — Produces:**
- `ZERO_OFFSET_MM = 85.0`, `SPAN_MM = 80`, `PAGE_MM = (170.0, 60.0)`
- `ruler_levels(dpi: int = 720, ink: int = 7) -> np.ndarray` (rows × cols, uint8)
- `value_column(v: float, dpi: int = 720) -> int`
- `write_ruler_job(root: Path) -> Path` (folder `<ts>_PLACEMENTRULER`, TIFF
  `PLACEMENTRULER_Page1_Clr1.tif`, `job_info.json` kind `placement_ruler`, `ruler.json`)
- `ruler_image_x_true(origin_to_edge_mm: float, diameter_mm: float) -> float`
- `measured_part_x(diameter_mm: float, value_mm: float) -> float`

- [ ] Step 1: tests — `value_column(0) == round(85*720/25.4)`; `ruler_levels().shape ==
  (round(60*720/25.4), round(170*720/25.4))`; the 10 mm line at value 0 is inked top to bottom
  (column `value_column(0)` all 7 in rows 0..h-1); a 1 mm tick at +1 inked only near the edges
  (middle row 0); values are only 0/7; `write_ruler_job` → JobStore scans it with layer_count 1,
  `kind == "placement_ruler"`, TIFF readable by PIL with size (cols, rows) and dpi 720;
  `ruler_image_x_true(300, 99.2) == pytest.approx(264.6)`; `measured_part_x(99.2, 3) ==
  pytest.approx(-38.4)`; round trip: with Image X from `ruler_image_x_true(o, d)` and value 0,
  `placement.from_reference(ix, measured_part_x(d, 0)) == pytest.approx(o)`.
- [ ] Step 2: run → FAIL (module missing).
- [ ] Step 3: implement; draw with `PIL.ImageDraw` on an "L" image then threshold to levels
  (labels via `ImageFont.load_default(size=…)`, U+2212 minus not needed — use "-"), reuse
  `write_levels_tiff`, mirror `write_ladder_job`'s job_info keys.
- [ ] Step 4: run → PASS. Step 5: commit `feat(ruler): ruler job and math`.

### Task 2: Per-layout geometry store (`control/placement.py`)

**Files:** Modify `control/placement.py`; Test `tests/test_placement.py` (append).

**Interfaces — Produces:** `LAYOUTS = ("standard", "flipped")`;
`load_geometry(folder, layout="standard")`, `save_geometry(folder, *, layout="standard",
**changes)`, `geometry_history(folder, limit=20, layout="standard")`; unknown layout →
`PlacementError`.

- [ ] Step 1: tests — save `pd_to_edge_mm=300` flipped → standard still None and
  `bed_geometry_flipped.json` exists; standard save still writes `bed_geometry.json`; history per
  layout; `load_geometry(folder, "sideways")` raises.
- [ ] Step 2: run → FAIL. Step 3: implement (file name helper `_files(layout)`). Also fix
  "centre"/"centred" in display strings and docstrings in this file.
- [ ] Step 4: run `tests/test_placement.py tests/test_placement_routes.py` → PASS. Commit.

### Task 3: Ruler routes + start hook

**Files:** Modify `api/placement_routes.py`, `api/app.py` (extract `_start_print`, wire new
router args); Test `tests/test_placement_routes.py` (append; Rig gains `jobs_root`,
`select_fn`, `start_fn` recording calls, optional `start_error`).

**Interfaces — Consumes:** Task 1, Task 2. **Produces:** router kwargs
`jobs_root_fn: Callable[[], Path | None]`, `select_job_fn: Callable[[Any], None]`,
`start_print_fn: Callable[[Any, dict[str, Any]], None]` (plan, run-metadata extra; raises
HTTPException on refusal). Endpoints `POST /api/placement/ruler/print` → `{folder, predicted,
image_x: {true_mm, meteor_mm}, layout}`; `POST /api/placement/ruler/finish {value_mm: float|None,
picks: str = ""}` → GET payload; GET adds `layout`, `layouts`, `ruler`. Pending state file
`.calibrations/ruler_pending.json`.

- [ ] Step 1: tests —
  - calibrated standard (manual pd_to_edge 300, `plan.meteor_control=True`): print → Meteor X =
    `ruler_image_x_true(300, 99.2)` (2 dp), selected job is the ruler, `start_fn` got a plan with
    `paper_mode`, `n_jet_passes == 1`, `printing.n_layers == 1`, `return_pass_jetting False`;
    saved settings object unchanged; GET `ruler.predicted` True.
  - finish `value_mm=3` → `pd_to_edge_mm == pytest.approx(from_reference(ix, measured_part_x(99.2,
    3)))` (= 303), source startswith "ruler"; Meteor X back to 355.00; selected job back to the
    ladder job; GET `ruler` None.
  - finish `value_mm=None` → nothing saved, restored.
  - uncalibrated → Image X stays 355 (Meteor's current), `predicted` False.
  - `meteor_control` False → 409 mentioning "Meteor control"; meteor None → 409.
  - `start_error` set → 409 passed through, Meteor X 355, job restored, no pending file.
  - printing → print 409; finish while printing → 409.
  - layout flipped (plan stand-in `SimpleNamespace`-wrapped via `dataclasses.replace` is not
    possible → use a tiny subclass-free wrapper: `rig.layout = "flipped"` read by a
    `layout_fn` kwarg) → finish saves flipped only; GET `layouts.standard.calibrated` unchanged.
  - software trigger (`meteor_trigger="force_pd"`, edge_gantry set) → finish saves
    `edge_gantry_mm` via `edge_from_reference`.
- [ ] Step 2: run → FAIL. Step 3: implement. Router takes `layout_fn: Callable[[], str]`
  (app passes `lambda: getattr(app.state.print_settings, "bed_layout", "standard")`); every
  geometry load/save inside the router uses it. In `app.py` move `print_start`'s body into
  `_start_print(plan, body, *, placed: dict | None, skip_placement: bool)`; `print_start` calls it
  unchanged; `start_print_fn=lambda plan, extra: _start_print(plan, PrintStartBody(name="placement
  ruler"), placed=extra, skip_placement=True)`. `_start_print` passes `plan` (not
  `app.state.print_settings`) to `validate`, pages check, and `printer().start`.
- [ ] Step 4: full backend gates. Commit `feat(placement): ruler print + finish per bed layout`.

### Task 4: Pick logic (`frontend/src/lib/ruler.ts`)

**Files:** Create `frontend/src/lib/ruler.ts`, `frontend/src/lib/ruler.test.ts`.

**Interfaces — Produces:** `type Picks = { middle: number | null; left: number | null; right:
number | null }`; `resolvePick(p: Picks, diameter: number): { value: number | null; source:
"middle" | "edges" | null; needsChoice: boolean; recommend?: "edges" | "middle"; edgeMid?:
number; width?: number; widthOk?: boolean; disagree?: number }`; `landsText(value: number,
predicted: boolean): string`; `RULER = { min: -80, max: 80 }`; `nearestTick(x: number): number`
(clamp + round).

- [ ] Step 1: tests — middle only 3 → value 3 source middle; edges −47/+53 & middle 3 → value 3
  source edges, widthOk; edges −42/+58 & middle 3 → needsChoice, recommend edges, disagree 5;
  edges −40/+72 & middle 3 → recommend middle (width 112); one edge only → ignored; edges only →
  value mid; `landsText(3, true)` "Jobs land 3 mm left of center"; `landsText(-2, true)` contains
  "right of center"; `landsText(0, true)` "Jobs land in the center"; `landsText(3, false)` has no
  "left"/"right"; `nearestTick(80.6) == 80`, `nearestTick(2.4) == 2`.
- [ ] Step 2: run → FAIL. Step 3: implement. Step 4: PASS. Commit.

### Task 5: UI + types + version

**Files:** Modify `frontend/src/lib/placement.ts` (types: `layout`, `layouts`, `ruler`),
`frontend/src/lib/api.ts` (`placementRulerPrint()`, `placementRulerFinish(value_mm, picks)`),
`frontend/src/components/PlacementCalibration.tsx` (flow per mockups s1–s5; old methods under
"Other ways"), fix "centre/centred" display text in `placement.ts`, `PlacementCard.tsx`,
settings copy; version bump + changelogs.

- [ ] Step 1: no unit test (UI); verification = Task 6 browser check. State this in the PR.
- [ ] Step 2: tsc + node tests + build green. Commit `feat(ui): ruler placement calibration`.

### Task 6: Browser verification on the simulator

- [ ] Run `vpi-serve --backend simulated --port 8031 --experiments-root <scratch>` with a fake
  MetPrint from `tests/test_meteor_remote.py::FakeMetPrint` on a spare port (`--meteor-host
  127.0.0.1 --meteor-port …`), Vite dev server pointed at it. Walk: card → Print ruler → paper →
  pick middle + edges → disagreement state → Save → status shows calibrated; screenshot each.
- [ ] Gates once more; push; open PR; ask Matt before merging.
