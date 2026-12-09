# Console makeover: design

Status: approved by Matt in chat, 2026-12-09.

Mockups are not in this public repo. They are in Matt's Dropbox under `software/vention/design/2026-12-09-console-makeover/`:
- `pages-job-print.html` is the approved direction. It has the Job and Print pages, a theme toggle, and the page header.
- `settings-styles-A-chosen.html` holds the three Settings entry styles; style **A, Apple list** was chosen.
- `settings-detail-view.html` shows the open-section layout (grouped side list, "‹ All settings").
- `print-early-directions-ABC.html` holds the three early directions that the combined design merged.

## Intent

The console works and its overall layout is right. It is hard to use for three reasons:
- **Hard to read.** The dark default is uppercase monospace on near-black. The light theme is beige and brown.
- **Every page shows everything at once.** Nothing marks what matters now or what to do next.
- **Settings is one numbered list of 14 sections.** It reads like a sequence, but it isn't one.

Matt wants the console to share the RFAM slicer's design language and philosophy (Formlabs PreForm-like: clean, light, one accent colour). He wants:
- each page laid out in a logical order;
- a header on each page with the important information and the main control buttons;
- a full technical tool. **No functionality may be lost.**

## Goals

1. **New look across the whole console:**
   - light theme by default, plus a dark theme that is easy to read;
   - one plain UI font;
   - one accent colour, Formlabs blue `#085cff`;
   - one type scale and a 4 px spacing grid.
2. **A shared page header on every main page.** It holds:
   - the page title and context;
   - 3 to 5 key readouts;
   - one "Next step" callout;
   - the page's main buttons, at most 3, one of them primary.
3. **Each page reads top to bottom in the order it's used.** Rarely used or advanced settings move into one-click folds, each fold showing a one-line summary of its contents.
4. **Settings becomes grouped Apple-style lists** (macOS System Settings) with a live status on every entry.
5. **Every existing control, readout and setting stays reachable.** Nothing gets deleted, at most one extra click away.

## Non-goals

- No change to the overall layout:
  - the tab set (Job, Priming, Print under the "Build" group label; then Control, Meteor, Runs, Analysis, Settings) and the tab order;
  - the right-hand Machine dock (resizable, collapsible);
  - the bottom status bar;
  - the camera studio overlay.
- No backend or API changes. If a header readout needs data the API doesn't provide, the readout is dropped or shows "—"; no endpoint is added in this project.
- No behaviour changes: same safety interlocks, gates, confirmations and lock messages.
- **Print settings stay two forms with their own drafts and save buttons** (designer's call):
  - `PrintConfigurator` keeps its "Save changes".
  - `RoutinePanel`'s sections become the folds, keeping "Set routine".
  - Precoat and postcoat stay in both forms, as today.
  - The "Settings saved" checklist item reflects only the dirty flags the code already tracks.
  - Merging them into one draft is a behaviour change and a possible follow-up, not part of this project.
- **No "done" ticks on the Job / Priming / Print tabs** (designer's call). The tabs are restyled as a segmented control under the "Build" group label. A ✓ would need new "done" logic and could show a false "done". The ✓ marks in the mockup were decoration.
- No new features. Hot Folder project grouping (#152) is already in and is only restyled.

## Anti-goals: these count as failures even if the result looks good

- A control, readout, toggle, link or setting that existed before can no longer be found.
- A header readout shows a value that isn't real. Unknown must look unknown ("—", muted): never `0`, never a healthy green.
- The dark theme is an automatic inversion of the light one with poor contrast.
- Safety affordances become less prominent: E-stop, lock/"take control" messages, fault and warn banners, version-skew ≠.
- Private research wording reaches the public repo or its screenshots, for example real Hot Folder job descriptions. See "Constraints".

## Constraints

- **Repo and stack:** `mattlmccoy/vention-printer-interface`, React + Vite, `frontend/`.
  - Colours live only in `frontend/src/theme.css` (its header says so). Components use `var(--…)` tokens.
  - About 52 hard-coded hex colours sit in components, mostly in plots and overlays (`BacklashPlot`, `ToleranceBand`, `CalibrationOverlay`, `CameraTiles`, `SettingsView`). They may stay where they encode data or overlay colours, but must read correctly in both themes.
- **Theme switching:**
  - `App.tsx` sets `document.documentElement.dataset.theme` from `localStorage` `vpi.theme` or `?theme=`.
  - Today dark is the default, and `App.tsx` writes `vpi.theme` on every load, so every lab browser already has `"dark"` stored even though no one chose it.
  - **New rule (designer's call):**
    - every browser switches to light once;
    - the choice is stored under a new key, `vpi.theme.v2`, written only when the user clicks the theme toggle;
    - `vpi.theme` is ignored from then on;
    - `?theme=` still wins.
- **The repo is public:**
  - Fixtures, screenshots and PR text must not include any real Hot Folder job description (`label.what`, `label.name`) or other unpublished research wording.
  - Use synthetic text (e.g. "Test cube, uniform level") and blur or crop job descriptions in screenshots.
- **Parallel work lands on main while this runs** (Meteor, cameras, job grouping). Keep each PR small, rebase often, and never take over another session's branch.
- **Machines:**
  - It must work in Chrome on macOS (lab Mac) and on Windows (lab PC), at 1280 px wide and up.
  - Below 1280 px nothing may clip; wrapping is fine.
- **Gates for every PR:**
  - `VITE_BASE=/vention-printer-interface/ npm run build`;
  - `node --experimental-strip-types --test src/lib/*.test.ts`;
  - backend gates only if backend files change (they shouldn't).
- **TDD:** pure logic (header readout formatting, status derivations, the theme-default rule, settings grouping) gets red-green tests in `src/lib/*.test.ts`. Visual changes get a browser check with screenshots instead, light and dark, attached to the PR.
- **Versions:** follow the repo convention at the time of each PR. Today that is an entry in `CHANGELOG.md` plus `frontend/src/lib/changelog.ts`, with the version bump per release.

## Approaches considered

1. **Restyle in place, one page per PR.** Chosen by Matt.
   - The first PR adds the new tokens, fonts and the shared page header. Each later PR converts one page.
   - The old look disappears page by page; git history is the fallback.
   - Keeps PRs reviewable and avoids long-lived conflicts with parallel work.
2. **New look behind an Appearance switch (Classic / New).** Rejected: every page and every new feature would need two sets of styles until Classic is deleted.
3. **One long branch, merged at the end.** Rejected: weeks of drift from main while other work changes the same files, ending in one large, risky merge.

**Keep the old design? No.** With option 1, the old look is gone once every page is converted.

## Decided design

### Tokens (`theme.css`)

- **Light (default), from the RFAM slicer:**

  | Token | Value |
  |---|---|
  | canvas | `#eef0f3` |
  | panel | `#ffffff` |
  | ink | `#1d2430` |
  | muted | `#5b6472` |
  | faint | `#8a93a0` |
  | line | `#e1e5ea` |
  | hover | `#f3f5f8` |
  | accent | `#085cff` |
  | accent-weak | `#e6efff` |
  | ok | `#2f7d4f` on `#e7f4ec` |
  | warn | `#8a4b00` on `#fff3de` |
  | err | `#c62828` on `#fdecec` |

- **Dark, as in mockup B:**

  | Token | Value |
  |---|---|
  | canvas | `#13171d` |
  | panel | `#1c222b` |
  | ink | `#e8ecf1` |
  | muted | `#a6b0bd` |
  | faint | `#7b8594` |
  | line | `#2d3540` |
  | accent | `#5b8cff` |
  | ok / warn / err | `#62c98f` / `#f2c46d` / `#ff8a8a` on 12–16 % tints |

  The dark theme must keep body text at WCAG AA 4.5:1 or better against its surface.
- **Axis colours stay categorical, one per axis:** printhead red, recoater blue, feed orange, build green. They're retuned per theme, and the mockups show the values. The live-green "glow" goes; liveness becomes a small dot.
- **Plot palette (`--plot-*`):** kept, checked against both canvases.
- **Shape:**
  - panels: 12 px radius with a soft shadow;
  - controls: 6–8 px radius;
  - E-stop: solid red, always visible.

### Type

- **UI font:** `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`.
- **Scale:** 11 / 12.5 / 14 / 17 px, with 20–22 px for header readout numbers.
- **Numbers:** `font-variant-numeric: tabular-nums`.
- **Monospace:** only for paths, ids, commands and code (e.g. the Hot Folder path, install commands).
- **Labels:** sentence case. Uppercase only for small group labels, with letter-spacing.
- **Fonts:** Space Mono and IBM Plex stay bundled if still used for code; otherwise they're removed in the last PR.

### Wording

- Plain names; acronyms are spelled out the first time they appear on a screen. Examples:
  - "Layer photos: Before jetting / After jetting / After heating", not "pre-jet / post-jet / post-heat";
  - "Powder handling", not "PRINT_SETTINGS · SPEEDS AND POSITIONS".
- Each button says what it does ("Start print", "Re-prime").
- A message says what's wrong and what to do.

### Page header (shared component)

```
[Title]  context line                                    [secondary] [secondary] [Primary]
[readout] [readout] [readout] [readout] [readout]  [ NEXT STEP: one sentence (ok | warn | err | info) ]
```

- **Readouts:** 3 to 5, each a label, a big number and a unit.
  - Data comes from existing status or API fields only.
  - Unknown shows "—" in muted text.
- **Next step:** one callout, coloured by kind.
  - It's derived from the same state the page already uses for its warnings.
  - It never invents new conditions.
- **Actions:** the page's existing main actions, moved or duplicated into the header.
  - A button that moves to the header is removed from the body, or kept in both places when it's also part of a step list. Nothing is lost either way.
- The callout uses the same messages as the page's current gates; it doesn't add new gating logic.

### Per-page content

The Job and Print rows match the mockup. For the other pages these are proposals: the builder confirms them against the real data the page has, and Matt approves each page from screenshots in its PR.

| Page | Readouts | Next step derived from | Header buttons |
|---|---|---|---|
| Job | selected job, layers × thickness, part size, resolution | selection / existing job warnings | Rescan, Manual print, **Continue to Priming →** |
| Priming | proposal: precoat plan, feed level vs. needed, primed for (plan) | existing primed / feed-budget checks | proposal: **Prime** (+ existing secondary) |
| Print | estimated time, layers, build height (of max), powder needed (of feed), heater | existing start gates (primed, feed, connection) | Re-prime, **Start print** (Start anyway stays as a secondary link) |
| Control | proposal: homed / not homed, armed, positions summary | existing NOT HOMED / lock / fault states | proposal: Home, Take control, Stop |
| Meteor | proposal: head state, host, queue | existing Meteor health states | proposal: Spit, Clean |
| Runs | proposal: runs listed, run drive connected?, latest run | existing library / drive states | proposal: Rescan, Offload |
| Analysis | builder proposes from the page | — | — |
| Settings | calibration date, worst error vs. 0.05 mm target, cameras assigned, operator version | existing calibration / validation / version-skew states | Rescan cameras, **Run calibration** |

**Print body:**
- left: the everyday settings, grouped "Layers", then "Heat and photos";
- the advanced groups are one-click folds, each with a summary line: powder handling, axis speeds, heat and exposure, nozzle purge, multipass, finish, advanced;
- right: a "Before you start" checklist (saved, primed, enough powder, start), with a fix button on each failing item.

**Print header while a print runs, and after** (approved by Matt):
- **Running or paused:** the header becomes the run header.
  - Readouts: layer *n* of *N*, elapsed / remaining time, build height, state.
  - Next step: what's happening now (e.g. "Layer 42 of 186: spreading"; when paused, "Paused: Resume or Abort").
  - Buttons: Pause or Resume, plus Next step in single-step mode.
  - **Abort is its own solid red button at the far right of the header,** always visible and never in a menu.
  - The existing command-bar functions all move into this header: state pill, progress, Pause, Resume / Next step, Abort and the single-step toggle.
  - The paused timeline stays in the body, unchanged.
- **Finished:** the header shows the finish card's stats.
  - Buttons: **Print again** as the primary, plus View in Runs.
  - The rest of the finish card stays in the body.

**Job body:** the sliced jobs list (with #152's project groups) on the left, the preview on the right.

### Settings: Apple list (style A)

- **Groups and order:**
  - **Calibration**, in first-time order: Calibration board → Capture pose → Calibrate → Validate → Calibration history → Manual calibration (marked advanced).
  - **Cameras:** Assign cameras, Camera settings, Camera inventory.
  - **Machine:** Pistons, Print pacing.
  - **Data and access:** Data offload, Remote access, Update & install.
- **Rows:**
  - each row has a coloured rounded-square icon (one colour per group), a name, a status on the right and a ›;
  - status colours: grey for neutral, amber for needs attention, green for OK;
  - the groups sit in rounded white boxes, in two columns at ≥ 1280 px.
- **Opening a row:**
  - opens the existing panel, unchanged inside;
  - a grouped side list on the left for jumping between sections, plus "‹ All settings" to go back.
  - The existing `sel` keys stay the same, including `unattended` for Camera inventory, so saved selections still land.
- **Row statuses** come from data the console already loads, or from existing read-only GET endpoints called when the list opens (designer's call): remote status, saved calibrations, health/version, drives, print settings. No new endpoints. A failed or unknown fetch shows the row's neutral description, never a guessed status. Examples from the live Mac, 2026-12-09:
  - Pistons: "Feed 84.0 · build 77.6 mm";
  - Remote access: "Off";
  - Validate: "0.075 mm worst · target 0.05";
  - Data offload: "No run drive connected".

- **Capture pose sits under Calibration** (designer's call), because calibration photos are taken at that pose.

### No functionality lost: the mechanism

- Each page PR starts by writing a **control inventory** for that page. It lists:
  - every button, input, toggle, select, link, fold, readout and message, with the condition that shows it;
  - where each one lives after the change.
- The inventory goes in the PR description.
- Before merge, a browser pass clicks or reveals every item on the list, in both themes.
- Existing tests must stay green. Tests that assert on visible text are updated only when the wording intentionally changed, and the PR lists them.

## PR sequence

0. Tokens, type, `PageHeader` component, the theme-default rule (TDD), status bar and top bar restyle. This PR also:
   - **swaps the token values and the UI font globally** (designer's call), keeping the token names, so every page is readable from day one, which was Matt's first complaint;
   - drops the global uppercase-monospace label styling.

   Later PRs change each page's structure: header, order, folds. `theme.test.ts`'s `REQUIRED_TOKENS` is extended, not renamed.
1. Settings: Apple list and detail view.
2. Print.
3. Job.
4. Priming.
5. Control.
6. Meteor.
7. Runs.
8. Analysis.
9. Cleanup: unused fonts and classes, leftover hard-coded colours, the camera studio and modal surfaces.

Each PR is merged and deployed before the next one starts. Matt approves each page from its screenshots.

## Left to the builder

- Component and CSS structure: keep `styles.css` or split it by page; make `PageHeader` a component or a set of classes.
- Exact icon glyphs. Stroke icons in the slicer's style are fine.
- Fold summaries: the wording, and which values to show from the existing settings.
- The order of PRs 4–8.
- Readouts for Priming, Control, Meteor, Runs and Analysis. Propose them in the page PR, using only data the page already has.
