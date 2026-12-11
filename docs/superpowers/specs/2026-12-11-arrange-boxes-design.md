# Arrange boxes: Edit page, balanced defaults, more quick actions — design

Approved by Matt 2026-12-11 ("these all look great!") on the clickable mockup
`vention/design/2026-12-11-arrange/mockup.html` (outside this repo).

## Why

Every page hand-places its boxes into fixed columns, so columns end up badly uneven — measured at
1440 px in the simulator: Meteor › Printing 475 px left vs 1,224 px right; Nozzles 1,391 vs 3,055
(Mute alone 2,925); Heads 457 vs 1,806. Matt also wants to put what matters most to him where he
looks, page by page.

## Goals

1. **Edit page** on pages with boxes: a button turns on edit mode; movable boxes wiggle and show a
   grip; drag a box (dnd-kit) into either column — siblings slide aside to show where it lands, the
   page scrolls while dragging, keyboard dragging works. **Done** leaves edit mode; **Reset to
   default** restores the page's default arrangement and quick-action set.
2. **Balanced defaults**, hand-set per page from the measured heights (not computed live, so
   nothing jumps while data loads).
3. **Mute folds**: one `<details>` line per head whose summary states what is muted.
4. **Quick actions**: add **Home recoater** and **Stop motion**; show **Heater off** only while the
   heater is on, **Cancel clean** only while a clean runs, **Clear fault** only when faulted. No
   "Home all" (Matt: sketchy). In edit mode each quick button gets a "show" tickbox, per page.

## Pages

| Page | Columns | Default (left │ right) |
|---|---|---|
| Meteor › Printing | 2 | Now printing, Swaths, Queue, Job events │ Encoder vs gantry, Head health |
| Meteor › Nozzles | 2 | Clear nozzles, Nozzle coverage │ Mute (folded), Missing nozzles — *changed from the mockup after measuring: folded Mute is still 1,149 px (16 heads + the E-STOP option), so this split is ~1,520 │ 1,300 px vs 880 │ 1,940* |
| Meteor › Heads | 2 | Heads, PrintEngine errors │ Printhead, Temperature, Rules, Head-power watchdog |
| Meteor › Setup | 2 | Waveforms, Encoder vs gantry calibration, System │ Head voltages, Outputs |
| Print (configure) | 2 | Powder stack │ Job → motion, Start |
| Control | 2 | Gantries, Motion │ Pistons, Heater, Controller |
| Runs | 1 | today's order (up/down only) |

Fixed, no Edit page button: Job, Priming, Analysis, Settings. Fixed bars on every page: quick-action
row, Meteor status strip / key figures, Print command bar.

## Constraints

- Layout and hidden quick actions are saved **per computer** (localStorage), per page key; Matt was
  asked whether Mac and PC should share and did not ask for sharing. *My call.*
- A saved layout is reconciled against the boxes present now: unknown ids dropped; a box that is
  present but not in the saved layout goes to **its default column**, at the end. *My call — the
  mockup legend said "shorter column"; the default column is predictable and is where the page
  author put it.* Boxes that render nothing right now (e.g. Runs cards with no run selected) are
  skipped and keep their slot.
- New dependency: `@dnd-kit/core` + `@dnd-kit/sortable` (+ `@dnd-kit/utilities`) — Matt chose it.
- **Stop motion** = `POST /api/motion/stop` (soft stop of all axes, not E-STOP). Enabled whenever a
  controller is connected and controllable, including during a print, because stopping must never be
  locked out; during a print it asks to confirm and says Abort on Print is the clean way. *My call.*
- **Home recoater** = home axis 4 only; same gating as Home printhead (control, not during a print).
- No change to any motion, interlock or backend behavior. Frontend only.
- Public repo: no private job text in fixtures or screenshots.

## Approaches (chosen: dnd-kit)

- **dnd-kit** (chosen): sortable lists across containers with animated gaps, auto-scroll, keyboard
  sensor; one ~35 KB dependency.
- Native HTML5 drag-and-drop: no dependency, but hand-drawn drop markers, rougher, no touch.
- CSS masonry auto-balance: fixes balance, not priority. Rejected (no drag).

## Left to the builder

Exact CSS of the wiggle/overlay (follow the mockup), the dnd-kit collision strategy, how each page
names its box ids (stable kebab-case).
