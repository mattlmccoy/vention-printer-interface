# Console makeover: PR 0 (foundation) + PR 1 (Settings) implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the new look across the whole console (light default, a readable dark theme, plain font, Formlabs blue), then rebuild Settings as Apple-style grouped lists with live statuses, losing no functionality.

**Architecture:**
- Token values change in `frontend/src/theme.css`; the token names stay, so every page restyles at once.
- `styles.css` drops the uppercase-monospace look.
- A shared `PageHeader` component plus pure helpers in `src/lib/` (`theme_pref.ts`, `page_header.ts`, `settings_groups.ts`, `settings_status.ts`) carry all logic, tested with `node --test`.
- `SettingsView.tsx` gets a list home and a detail view that renders the existing panels unchanged.

**Tech Stack:** React 18 + Vite 5, TypeScript, plain CSS, `node --experimental-strip-types --test`.

**Spec:** `docs/superpowers/specs/2026-12-09-console-makeover-design.md`

## Global Constraints

- Frontend only. No backend files, no new endpoints. Existing GET endpoints may be called (`api.health`, `api.remoteStatus`, `api.calibrations`, `api.offloadDrives`, `api.printSettings`).
- No functionality lost. Every PR description carries a **control inventory**: every button, input, toggle, select, link, fold, readout and message on the touched surface, its condition, and where it lives now.
- Light is the default. The theme preference is stored under `vpi.theme.v2`, written only when the user clicks the toggle. Legacy `vpi.theme` is ignored. `?theme=` wins.
- **Light tokens:**
  - canvas `#eef0f3`, panel `#ffffff`, ink `#1d2430`, muted `#5b6472`, faint `#8a93a0`, line `#e1e5ea`, hover `#f3f5f8`;
  - accent `#085cff`, accent-weak `#e6efff`;
  - ok `#2f7d4f`/`#e7f4ec`, warn `#8a4b00`/`#fff3de`, err `#c62828`/`#fdecec`.
- **Dark tokens:**
  - canvas `#13171d`, panel `#1c222b`, ink `#e8ecf1`, muted `#a6b0bd`, faint `#7b8594`, line `#2d3540`;
  - accent `#5b8cff`;
  - ok/warn/err `#62c98f`/`#f2c46d`/`#ff8a8a` on 12–16 % tints.
- Body text contrast is at least 4.5:1 (WCAG AA) on its surface, in both themes.
- **Type:**
  - UI font `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`;
  - scale 11 / 12.5 / 14 / 17 px, 20–22 px for readout numbers;
  - `tabular-nums` on numbers;
  - monospace only for paths, ids, commands and code;
  - sentence case, uppercase only for small group labels.
- Unknown values render as `—` in muted text, never `0` and never a healthy colour.
- **Public repo:** no real Hot Folder job descriptions or other unpublished research wording in fixtures, screenshots or PR text. Use synthetic text.
- **Gates for each PR:**
  - `cd frontend && VITE_BASE=/vention-printer-interface/ npm run build`, with exit 0;
  - `node --experimental-strip-types --test src/lib/*.test.ts`, with fail 0;
  - screenshots in light and dark at 1440 and 1280 px, attached to the PR.
- **Changelog:** add an entry in `CHANGELOG.md` and `frontend/src/lib/changelog.ts`, following the convention on main at PR time.
- **Do not merge.** Open the PR; Matt approves from the screenshots.

## Review Focus

1. **The operator is unreachable, or a GET fails.** Every Settings row falls back to its neutral description and the header readouts show `—`: no green, no guessed status. Covered by Task 7 `rowStatus with all sources missing`.
2. **A lab browser has legacy `vpi.theme = "dark"` stored.** It opens in light once; after a toggle to dark it stays dark across reloads. Covered by Task 1 tests.
3. **Same version, different commit** (`0.25.1·aaf07ab` vs `0.25.1·b1ca85b`). The Update row warns rather than showing "up to date". Covered by Task 7 `update row warns when builds differ`.
4. **No active calibration, or validation status "none".** The Validate row warns "Not validated" instead of crashing on a missing `latest`. Covered by Task 7.
5. **A 1280 px window with long statuses.** Rows truncate with an ellipsis, the › never wraps, and nothing clips. Browser check in Task 8 step 5.

---

## PR 0: foundation (branch `feat/makeover-foundation` off main)

### Task 1: Theme preference rule

**Files:**
- Create: `frontend/src/lib/theme_pref.ts`
- Create: `frontend/src/lib/theme_pref.test.ts`
- Modify: `frontend/src/App.tsx:57-67` (theme state and the effect that writes `vpi.theme`)

**Interfaces:**
- Produces:
  - `export type Theme = "light" | "dark"`
  - `export const THEME_KEY = "vpi.theme.v2"`
  - `export function resolveTheme(query: string | null, stored: string | null): Theme`

- [ ] **Step 1: Write the failing tests** in `theme_pref.test.ts`:
```ts
test("defaults to light when nothing is stored", () => assert.equal(resolveTheme(null, null), "light"));
test("a stored v2 choice wins", () => assert.equal(resolveTheme(null, "dark"), "dark"));
test("?theme= beats storage", () => assert.equal(resolveTheme("light", "dark"), "light"));
test("junk values fall back to light", () => assert.equal(resolveTheme("blue", "x"), "light"));
test("the key is versioned so the old auto-written value is ignored", () => assert.equal(THEME_KEY, "vpi.theme.v2"));
```
- [ ] **Step 2: Run the tests.** `cd frontend && node --experimental-strip-types --test src/lib/theme_pref.test.ts`. Expected: FAIL, cannot find module `./theme_pref.ts`.
- [ ] **Step 3: Implement `resolveTheme`,** then wire `App.tsx`:
  - initial state = `resolveTheme(query, storage?.getItem(THEME_KEY))`;
  - the effect only sets `document.documentElement.dataset.theme`;
  - `storage.setItem(THEME_KEY, next)` moves into the toggle's click handler;
  - delete the `vpi.theme` write.
- [ ] **Step 4: Re-run.** Expected: 5 pass.
- [ ] **Step 5: Commit.** `feat(theme): light by default; remember only an explicit theme choice`

### Task 2: Tokens

**Files:**
- Modify: `frontend/src/theme.css` (whole token blocks)
- Modify: `frontend/src/lib/theme.test.ts` (`REQUIRED_TOKENS`, the accent test, a new contrast test)

**Interfaces:**
- Produces:
  - all existing token names, unchanged;
  - new tokens `--accent-weak`, `--hover`, `--ok`, `--ok-bg`, `--radius-panel` (12px), `--shadow-panel` (`0 1px 2px` + `0 4px 16px` at 6–8 % ink).
- Later tasks use only `var(--…)` tokens.

- [ ] **Step 1: Update the tests first:**
  - extend `REQUIRED_TOKENS` with the five new tokens;
  - replace `live green and accent amber are the spec values` with `light accent is #085cff and dark accent is #5b8cff`. The bare `:root` block holds `--accent: #085cff`, and the `:root[data-theme="dark"]` block holds `--accent: #5b8cff`;
  - add `body text meets 4.5:1 in both themes`. A test-local `contrast(hexA, hexB)` (WCAG relative-luminance formula) asserts ≥ 4.5 for `--fg` on `--panel` and `--fg` on `--bg`, and ≥ 4.5 for `--muted` on `--panel`, in each block.
- [ ] **Step 2: Run** `node --experimental-strip-types --test src/lib/theme.test.ts`. Expected: FAIL on the missing tokens and the accent value.
- [ ] **Step 3: Rewrite `theme.css`:**
  - the bare `:root` becomes the light palette, with `color-scheme: light`;
  - the old dark values move to `:root[data-theme="dark"]` with the dark palette from Global Constraints (`color-scheme: dark`);
  - mapping: `--bg` = canvas, `--bg-deep` = panel-2 (`#f7f8fa` / `#222934`), `--fg` = ink, `--fg-strong` = ink at full strength, `--label` = muted;
  - `--live` = ok, and `--live-glow`/`--live-glow-dim` become `none`;
  - `--warn` = warn ink, `--err-btn` stays a red that clears AA with white text;
  - axis traces: light `#d9534f` ph, `#2b7de9` rc, `#e08a1e` feed, `#2f9a5b` part; dark `#ff7b72`, `#6aa7ff`, `#f0a548`, `#5fcf8a`;
  - `--font-ui` becomes the system stack;
  - `--fs: 12.5px`;
  - keep the `@font-face` blocks, since the font tests stay valid.
- [ ] **Step 4: Re-run the whole suite** `node --experimental-strip-types --test src/lib/*.test.ts`. Expected: fail 0.
- [ ] **Step 5: Commit.** `feat(theme): slicer palette, light default, readable dark`

### Task 3: Type pass in `styles.css`

**Files:**
- Modify: `frontend/src/styles.css`. Selectors with `font-family: var(--font-mono)` or `text-transform: uppercase`: 124 and 35 occurrences today.
- Modify: `frontend/src/lib/theme.test.ts` (one new test)

**Interfaces:**
- Produces: `.mono` stays the opt-in class for code, paths and ids.
- Consumes: Task 2 tokens.

- [ ] **Step 1: Write the failing test** `uppercase only on small group labels`. It parses `styles.css` rules and asserts that every rule containing `text-transform: uppercase` has a selector in `["`.tabgroup .tglabel`", "`.grp-label`", "`.ph-ro small`", "`.ph-next small`"]`.
- [ ] **Step 2: Run it.** Expected: FAIL, listing the current uppercase selectors.
- [ ] **Step 3: Edit `styles.css`:**
  - drop `text-transform: uppercase` and the wide letter-spacing everywhere except the allowlist;
  - replace `var(--font-mono)` with `var(--font-ui)` in UI text: wordmark, tabs, pills, buttons, section headings `.sec-h`, status bar, labels;
  - keep mono on `.mono`, `pre`, `code`, path and id classes, and numeric readouts that already opt into `.mono`;
  - switch numeric readouts to `font-variant-numeric: tabular-nums`;
  - panels and cards use `var(--radius-panel)` and `var(--shadow-panel)`;
  - add `.grp-label`.
- [ ] **Step 4: Run the whole suite** plus `VITE_BASE=/vention-printer-interface/ npm run build`. Expected: fail 0, exit 0.
- [ ] **Step 5: Commit.** `feat(styles): plain UI font and sentence case across the console`

### Task 4: `PageHeader`

**Files:**
- Create: `frontend/src/lib/page_header.ts`
- Create: `frontend/src/lib/page_header.test.ts`
- Create: `frontend/src/components/PageHeader.tsx`
- Modify: `frontend/src/styles.css` (add `.ph*` rules)

**Interfaces:**
- Produces:
  - `export type NextKind = "ok" | "warn" | "err" | "info"`
  - `export interface Readout { label: string; value: number | string | null | undefined; unit?: string; digits?: number }`
  - `export function fmtReadout(value: Readout["value"], digits?: number): string`
  - `PageHeader(props: { title: string; context?: string; readouts: Readout[]; next?: { kind: NextKind; label?: string; text: ReactNode }; actions?: ReactNode })`
- CSS classes: `.ph`, `.ph-top`, `.ph-actions`, `.ph-tiles`, `.ph-ro`, `.ph-next.ok|warn|err|info`.

- [ ] **Step 1: Write the failing tests:**
```ts
test("unknown is a dash", () => { for (const v of [null, undefined, NaN, ""]) assert.equal(fmtReadout(v), "—"); });
test("zero is a real zero", () => assert.equal(fmtReadout(0), "0"));
test("digits round", () => assert.equal(fmtReadout(19.2345, 1), "19.2"));
test("strings pass through", () => assert.equal(fmtReadout("PASSTEST_FILL"), "PASSTEST_FILL"));
```
- [ ] **Step 2: Run.** Expected: FAIL, module missing.
- [ ] **Step 3: Implement `fmtReadout` and `PageHeader`:**
  - the layout matches the spec sketch: title and context on the left, actions on the right, a tiles row with the next callout as the last, wider tile;
  - unknown values get class `.unknown` (muted);
  - at most 5 readouts render; extra ones are dropped with a `console.warn` in dev only.
- [ ] **Step 4: Run the suite and the build.** Expected: pass.
- [ ] **Step 5: Commit.** `feat(ui): shared PageHeader with honest unknown readouts`

### Task 5: Top bar and status bar restyle, then open PR 0

**Files:**
- Modify: `frontend/src/App.tsx:176-200` (the header markup only where class names need to change)
- Modify: `frontend/src/components/StatusBar.tsx`
- Modify: `frontend/src/styles.css` (`.top`, `.wordmark`, `.tabs`, `.tabgroup`, `.bt`, `.pill`, `.iconbtn`, `.statusbar`)
- Modify: `CHANGELOG.md`, `frontend/src/lib/changelog.ts`

**Interfaces:**
- Consumes: Task 2 and 3 tokens and classes.

- [ ] **Step 1: Write the top-bar and status-bar control inventory** from the current code into the PR draft:
  - wordmark;
  - Build group with Job / Priming / Print;
  - Control / Meteor / Runs / Analysis / Settings (`cameras` view highlights Settings);
  - connection pill with lock icon and its popover;
  - handshake pill;
  - busy text;
  - camera studio button;
  - dock toggle;
  - theme toggle;
  - E-stop;
  - help;
  - every status bar item, including the version label and `≠`.
- [ ] **Step 2: Restyle:**
  - Build tabs become a segmented control (accent on the active one, no ✓);
  - the other tabs become plain text links;
  - the wordmark is in sentence case ("Vention Printer Interface");
  - E-stop stays solid red and full size;
  - the status bar uses plain words with dots.
  - No item is removed.
- [ ] **Step 3: Browser check.** `preview_start` the dev server. In both themes at 1440 and 1280 px, click every inventory item and screenshot. Expected: every item present and working, nothing clipped.
- [ ] **Step 4: Gates, changelog, PR.** Build exit 0 and node fail 0. Open the PR "feat(ui): console makeover foundation" with the inventory and screenshots. Don't merge.

## PR 1: Settings (branch `feat/makeover-settings` off main after PR 0 merges)

### Task 6: Settings groups

**Files:**
- Create: `frontend/src/lib/settings_groups.ts`
- Create: `frontend/src/lib/settings_groups.test.ts`

**Interfaces:**
- Produces:
  - `export type SettingsKey = "board" | "pose" | "calib" | "validate" | "history" | "manual" | "assign" | "camset" | "unattended" | "pistons" | "pacing" | "offload" | "remote" | "update"`
  - `export interface SettingsItem { key: SettingsKey; title: string; sub: string; icon: string }`
  - `export interface SettingsGroup { id: "calibration" | "cameras" | "machine" | "data"; title: string; items: SettingsItem[] }`
  - `export const SETTINGS_GROUPS: readonly SettingsGroup[]`

- [ ] **Step 1: Write the failing tests:**
```ts
const OLD_KEYS = ["pistons","assign","camset","board","calib","validate","history","pose","manual","unattended","offload","pacing","remote","update"];
test("every existing section survives exactly once", () => {
  const keys = SETTINGS_GROUPS.flatMap((g) => g.items.map((i) => i.key));
  assert.deepEqual([...keys].sort(), [...OLD_KEYS].sort());
});
test("calibration is in first-time order", () => assert.deepEqual(SETTINGS_GROUPS[0].items.map((i) => i.key), ["board","pose","calib","validate","history","manual"]));
test("groups in spec order", () => assert.deepEqual(SETTINGS_GROUPS.map((g) => g.title), ["Calibration","Cameras","Machine","Data and access"]));
```
- [ ] **Step 2: Run.** Expected: FAIL, module missing.
- [ ] **Step 3: Implement.**
  - Titles come from the spec, e.g. "Assign cameras", "Calibration history", "Update & install".
  - `sub` keeps today's descriptions from `SettingsView.tsx:641-655`.
  - `icon` is a short glyph id rendered by the view.
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Commit.** `feat(settings): grouped sections, same 14 keys`

### Task 7: Row statuses and the next step

**Files:**
- Create: `frontend/src/lib/settings_status.ts`
- Create: `frontend/src/lib/settings_status.test.ts`
- Create: `frontend/src/lib/fixtures/settings_sources_20261209.json`. Capture it from the lab Mac's operator: `GET /api/vision/calibrations`, `/api/offload/drives`, `/api/remote/status` (drop `link_file` and `log`), and from `/api/print-settings` only `plan.feed_piston_max_mm` / `plan.build_piston_max_mm`. Grep the file for private wording before committing.

**Interfaces:**
- Consumes: `SettingsKey`, `SETTINGS_GROUPS` (Task 6); `CalibrationSummary` and `validationBadge` from `lib/calibration_history.ts`; `RemoteStatus`, `Drive`, `Health` from `lib/api.ts`; `versionLabel` from `lib/version_label.ts`.
- Produces:
  - `export type Tone = "ok" | "warn" | "neutral"`
  - `export interface RowStatus { text: string; tone: Tone }`
  - `export interface SettingsSources { plan?: Record<string, unknown> | null; remote?: RemoteStatus | null; calibrations?: CalibrationSummary[] | null; drives?: Drive[] | null; health?: Health | null; siteVersion: string; siteBuild: string }`
  - `export function rowStatus(key: SettingsKey, src: SettingsSources): RowStatus`
  - `export function settingsNext(src: SettingsSources): { kind: "ok" | "warn"; text: string }`

- [ ] **Step 1: Write the failing tests** against the captured fixture:
  - `pistons shows both maxes` → `{ text: "Feed 84.0 · build 77.6 mm", tone: "neutral" }`.
  - `calib names the active calibration` → `{ text: "Active since 27 Oct", tone: "ok" }`.
  - `validate warns when the active one failed` → `{ text: "0.075 mm worst · target 0.05", tone: "warn" }`.
  - `history counts saved calibrations` → `{ text: "2 saved", tone: "neutral" }`.
  - `offload warns with no drive` → `{ text: "No run drive connected", tone: "warn" }`.
  - `remote off` → `{ text: "Off", tone: "neutral" }`.
  - `update row warns when builds differ`: health `{version:"0.25.1", build:"b1ca85b"}` with site `0.25.1`/`aaf07ab` → `tone: "warn"`. `update up to date` with equal builds → `{ text: "0.25.1 · up to date", tone: "ok" }`.
  - `validate with status none` → `{ text: "Not validated", tone: "warn" }`.
  - `rowStatus with all sources missing`: every key returns its item's `sub` with `tone: "neutral"`.
  - `next step points at calibration first`: with the fixture, `settingsNext` → `{ kind: "warn", text: "Calibration misses the 0.05 mm target. Run the plate calibration, then validate." }`. With all sources missing → `{ kind: "ok", text: "Nothing needs attention." }`. When warns are present, the priority is validate → calib → update → offload.
- [ ] **Step 2: Run.** Expected: FAIL, module missing.
- [ ] **Step 3: Implement.**
  - Dates format as "27 Oct" (`en-GB`, day-month).
  - Numbers use the given decimals.
  - Keys without a data rule (board, pose, manual, assign, camset, unattended, pacing) return their `sub` as neutral.
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Commit.** `feat(settings): live row statuses from existing endpoints`

### Task 8: Settings list and detail view, then open PR 1

**Files:**
- Modify: `frontend/src/components/views/SettingsView.tsx:630-732`. Leave the `Piston`, `CaptureCalibration`, `CalibrationForm`, `DataOffloadPanel`, `PrintPacingPanel` and `UpdatePanel` subcomponents untouched.
- Modify: `frontend/src/styles.css` (add `.slist*` and `.sdetail*` rules)
- Modify: `CHANGELOG.md`, `frontend/src/lib/changelog.ts`

**Interfaces:**
- Consumes: `PageHeader`, `fmtReadout` (Task 4); `SETTINGS_GROUPS` (Task 6); `rowStatus`, `settingsNext` (Task 7); `api.health`, `api.remoteStatus`, `api.calibrations`, `api.offloadDrives`, `api.printSettings`.

- [ ] **Step 1: Write the Settings control inventory** from the current file: all 14 sections and every control inside each panel block at lines 676–729, including the pistons lock message, "Identify & assign cameras…", "Rescan devices", the Advanced (manual capture) fold, and every panel component.
- [ ] **Step 2: Build the view.**
  - **State:** `view: "list" | "detail"`, plus the existing `sel`. Opening a row sets both. Existing callers that land on `sel` (e.g. the `cameras` view or a quick-start link) open `detail`.
  - **Sources:** fetch the five GETs once on mount with `Promise.allSettled`; a rejected fetch leaves that source `null`.
  - **Header:**
    - readouts Calibration (date), Worst error (`max_mm`, unit "mm · target 0.05"), Operator (version);
    - next from `settingsNext`;
    - actions: Rescan cameras (the existing `call("rescan cameras", () => api.visionDevices())`) and **Run calibration** (opens `calib`).
    - The spec's "cameras assigned" readout is dropped: camera roles live partly in the browser and partly on the server, so no single real count exists.
  - **List:** two columns at ≥ 1280 px. Each group is a rounded white box with a `.grp-label`. A row has a coloured icon square (one colour per group, from tokens), the title, the status (tone colour, with `text-overflow: ellipsis`) and a ›.
  - **Detail:** a grouped side list with "‹ All settings", and the pane renders exactly today's JSX for `sel`.
- [ ] **Step 3: Gates.** Build exit 0, node fail 0.
- [ ] **Step 4: Browser check of the inventory.** `preview_start`, both themes. Open every row, find every inventoried control, go back. Then point the operator at nothing (stop the preview operator, or use a bad base) and confirm every row is neutral and every readout is `—`.
- [ ] **Step 5: 1280 px check.** Long statuses truncate, the › stays on the row, nothing clips. Take screenshots: the list (light and dark), a detail view, and the unreachable state.
- [ ] **Step 6: Changelog, commit, PR** "feat(settings): Apple-style grouped settings with live statuses", with the inventory and screenshots. Don't merge.
