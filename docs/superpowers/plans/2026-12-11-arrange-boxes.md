# Arrange boxes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Edit-page drag-to-arrange on Meteor (4 tabs), Print, Control and Runs, with balanced defaults, folded Mute, and five more quick actions.

**Architecture:** Pure layout logic (`lib/board_layout.ts`) decides column contents from saved + default + present ids and owns localStorage; a `<Board>` component renders columns with dnd-kit sortable containers; `useEditPage(page)` holds edit state and Reset. Pages hand their boxes to `<Board>` as `{id → node}` with a default `string[][]`. Quick actions gain per-page hidden set and conditional buttons from pure `quickExtras()`.

**Tech Stack:** React 18 + Vite + TS, `node --test` for `lib/*.test.ts`, `@dnd-kit/core` `@dnd-kit/sortable` `@dnd-kit/utilities`.

**Spec:** `docs/superpowers/specs/2026-12-11-arrange-boxes-design.md`

## Global Constraints

- Frontend only; no backend, motion or interlock change.
- localStorage keys: `vpi.layout.v1.<page>` (string[][]), `vpi.quickHidden.v1.<page>` (string[]).
- Page keys: `meteor-printing`, `meteor-nozzles`, `meteor-heads`, `meteor-setup`, `print`, `control`, `runs`.
- Defaults exactly as the spec's Pages table.
- Gates before every push: `npx tsc -p tsconfig.json --noEmit` && `node --experimental-strip-types --test src/lib/*.test.ts` && `VITE_BASE=/vention-printer-interface/ npm run build`; push only behind `&&`.
- Release 0.46.0: `backend/vention_printer_interface/__init__.py`, `backend/pyproject.toml`, `backend/uv.lock`, `CHANGELOG.md`, `frontend/src/lib/changelog.ts`.
- Worktree has its own `node_modules` (`npm ci`), never the shared symlink, because a dependency is added.

## Review Focus

1. Saved layout from an older build names a box that no longer exists → dropped, page still renders (Task 1 test).
2. Code adds a new box after a user saved a layout → box appears in its default column, not lost (Task 1 test).
3. Corrupt / non-array localStorage value → defaults, no crash (Task 1 test).
4. A conditional box renders nothing (Runs with no run selected) → skipped without collapsing others' saved slots (Task 1 test: `present` filter keeps saved order of the rest).
5. Stop motion during a print → still enabled, asks to confirm (Task 2 test on `quickExtras`).

---

### Task 1: Layout logic

**Files:** Create `frontend/src/lib/board_layout.ts`, `frontend/src/lib/board_layout.test.ts`

**Interfaces — Produces:**
- `type Layout = string[][]`
- `resolveLayout(saved: unknown, defaults: Layout, present: readonly string[]): Layout` — columns = defaults.length; keep saved order of ids that are present; append present ids missing from saved to their default column (column 0 if not in defaults); unknown ids dropped; invalid `saved` → defaults filtered by present.
- `moveItem(layout: Layout, id: string, toCol: number, toIndex: number): Layout` — immutable.
- `loadLayout(store, page): unknown`, `saveLayout(store, page, l: Layout): void`, `clearLayout(store, page): void`
- `loadHidden(store, page): Set<string>`, `saveHidden(store, page, s: ReadonlySet<string>): void`, `clearHidden(store, page)`.
- `Store = Pick<Storage, "getItem" | "setItem" | "removeItem"> | null`; all storage calls swallow errors.

- [ ] Step 1: tests `resolve keeps saved order`, `drops unknown ids`, `new box goes to its default column`, `invalid saved falls back to defaults` (`"x"`, `{}`, `[[1]]`), `absent box skipped, rest keep order`, `moveItem across columns`, `moveItem within a column`, `load/save/clear round-trip with a Map-backed store`, `hidden set round-trip`.
- [ ] Step 2: run `node --experimental-strip-types --test src/lib/board_layout.test.ts` → FAIL (module missing).
- [ ] Step 3: implement.
- [ ] Step 4: run → PASS.
- [ ] Step 5: commit `feat(layout): pure board layout + storage`.

### Task 2: Quick actions

**Files:** Modify `frontend/src/lib/quick_actions.ts` (+ test), `frontend/src/components/QuickActions.tsx`

**Interfaces — Produces:** `quickExtras(i: { controllable: boolean; printActive: boolean; heaterOn: boolean | null; cleanRunning: boolean; faulted: boolean }): { homeRecoater: string | null; stop: string | null; stopConfirm: string | null; heaterOff: boolean; cancelClean: boolean; clearFault: boolean }`. `QuickActions` props become `{ gates, call, page: string, editing?: boolean, hidden?: ReadonlySet<string>, onToggle?: (id: string) => void }`. Button ids: `spit clean park homePrinthead homeRecoater stop heaterOff cancelClean clearFault`.

- [ ] Step 1: tests — `homeRecoater` null when controllable & idle, "locked during a print" when printing, "take control (ARM) first" when not controllable; `stop` null when controllable even while printing, `stopConfirm` non-null only while printing; `heaterOff` true only when `heaterOn === true`; `cancelClean` only when `cleanRunning`; `clearFault` only when `faulted`.
- [ ] Step 2: run → FAIL. Step 3: implement `quickExtras`; wire buttons (`api.home([4])`, `api.stop()` with `window.confirm(stopConfirm)` when set, `api.heaterOff()`, `api.meteorCleanCancel()`, `api.clearFault()`); `cleanRunning = tel?.clean?.state === "running"`, `heaterOn = status controller heater.on` (pass `status` prop), `faulted = controller.state === "fault"`. In editing, each button gets a "show" checkbox (calls `onToggle`) and stays unclickable; outside editing hidden ids don't render. Step 4: PASS. Step 5: commit.

### Task 3: Mute folds

**Files:** Modify `frontend/src/lib/mute.ts` (+ test), `frontend/src/components/meteor/MuteCard.tsx`

**Interfaces — Produces:** `muteLine(m: { rows12: boolean; rows34: boolean }): string` → `"nothing muted" | "rows 1–2 muted" | "rows 3–4 muted" | "whole head muted"`.

- [ ] Steps: test the four cases → FAIL → implement → each head section becomes `<details className="mtr-fold" open={muted}>` with `<summary>Head h · HDC p:h — {muteLine(m)}</summary>` → PASS → commit.

### Task 4: Board + Edit page components

**Files:** `npm i @dnd-kit/core @dnd-kit/sortable @dnd-kit/utilities` (package.json + lock); Create `frontend/src/components/Board.tsx`, `frontend/src/components/EditPage.tsx`; styles in `frontend/src/styles.css`.

**Interfaces — Consumes:** Task 1. **Produces:**
- `<Board page: string; defaults: Layout; items: Record<string, ReactNode>; editing: boolean; widths?: string />` — items whose node is null/false are "absent"; `widths` = grid-template-columns (default `minmax(0,1.35fr) minmax(0,1fr)`; 1 column when `defaults.length === 1`). Saves via `saveLayout` on drag end; keyed remount on reset.
- `useEditPage(page: string): { editing: boolean; start(): void; done(): void; reset(): void; epoch: number; hidden: Set<string>; toggleHidden(id: string): void }` — `reset` clears layout + hidden for the page and bumps `epoch` (pass as `key` to Board).
- `<EditPageButton ep />`, `<EditBar ep />` (copy from the mockup: "Drag boxes to rearrange this page. Fixed bars stay put; untick a quick action to hide it here.").

Not unit-testable (DOM + dnd-kit): verification = simulator drag check in Task 6.

- [ ] Steps: implement with `DndContext` (PointerSensor distance 6, KeyboardSensor + `sortableKeyboardCoordinates`), one `SortableContext` per column (`verticalListSortingStrategy`), `onDragOver` moves between columns, `DragOverlay` shows the lifted box; wiggle/grip/slot CSS from the mockup; drag disabled when not editing → tsc + build pass → commit.

### Task 5: Pages

**Files:** `components/meteor/LiveTab.tsx`, `components/views/MeteorView.tsx` (Nozzles, Setup, header button), `components/meteor/HealthPanel.tsx`, `components/views/PrintConfigurator.tsx` (`cards-2` → Board), `components/views/ControlView.tsx` (`axes-2x2` + `cards-3` → one Board; drop the "axes"/"operations" sec-h), `components/views/RunsView.tsx` (`grid-gap` cards → 1-column Board), plus `QuickActions` callers (`page`, `editing`, `hidden`, `onToggle`, `status`).

- [ ] Steps: each page builds `items` with stable ids and the spec defaults; Meteor holds one `useEditPage` per tab key (`meteor-${tab}`) with the button in `mtr-head`; Print/Control put `EditPageButton` at the end of their quick-action row; Runs in its header row → tsc + all node tests + build pass → commit per page group.

### Task 6: Verify, release, ship

- [ ] Simulator (vpi-fakemeteor + a Vite dev server on this worktree): each page renders the default; Edit page → drag a box across columns → reload → arrangement persisted; Reset → default; hide a quick action → gone outside edit; measure column heights on Meteor tabs (expect each tab's columns within ~35%).
- [ ] Screenshots to Matt (Meteor Printing default + editing, Nozzles folded, Control, quick row).
- [ ] Bump 0.46.0 + changelog; gates; privacy grep; push; PR; CI; merge; Pages deploy; pull Mac checkout.
