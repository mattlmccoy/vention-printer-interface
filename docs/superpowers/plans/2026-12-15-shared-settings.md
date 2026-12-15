# Shared Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline). Steps use checkboxes.

**Goal:** Every computer's operator shares print/priming settings, speed limits, calibrations and camera settings through a Dropbox folder, automatically, never mid-print.
**Architecture:** A pure three-way-by-hash file sync engine (`control/shared_settings.py`) driven by a 5 s background thread in the app, with per-item reload hooks; camera settings move from browser localStorage to an operator endpoint.
**Tech Stack:** Python/FastAPI/pytest; React/TS/node:test.
**Spec:** `docs/superpowers/specs/2026-12-15-shared-settings-design.md`

## Global Constraints
- Never pull while a print or macro is RUNNING/PAUSED; push is always allowed.
- Pulled JSON goes through the existing bounded loaders; per-machine files are never in the registry.
- Atomic writes (temp + rename) on both sides; never delete a file in the shared folder.
- Off (status "no shared folder") when the jobs root is the install fallback.

## Review Focus
1. Push/pull ping-pong (a pull counted as a local change) — base updated after every copy; test.
2. Dropbox delivering a half-written file — atomic write + JSON-parse check before pull; test with a truncated file.
3. A pull mid-print — deferred; test.
4. Both machines edit — newer wins, loser kept as `.conflict-*`; test.
5. Empty shared folder vs. a new machine joining an existing folder — seed vs. shared-wins; tests.

### Task 1: Sync engine — `control/shared_settings.py` + `tests/test_shared_settings.py`
Produces: `ITEMS: dict[str, ItemSpec]` (name → files/globs relative to root), `SharedSync(root: Path, shared: Path, machine: str)`, `.sync(busy: bool) -> SyncReport` (`pushed`, `pulled`, `deferred`, `conflicts`: lists of item names), `.status() -> dict[str, dict]` (per item: state, machine, at).
- [ ] tests (red): seed-empty-shared pushes all; second machine with no base pulls; local edit pushes + manifest machine; shared edit pulls; pull deferred when busy, applied when idle; both edited → newer wins + conflict file; truncated JSON in shared is not pulled; no ping-pong (sync twice → second is a no-op); per-machine files never copied.
- [ ] implement; green; commit.

### Task 2: App wiring — resolve folder, thread, reload hooks, `GET /api/shared-settings`
- [ ] tests (red, API): with a shared dir, PUT print-settings → file appears in shared; writing a newer shared `.limits.json` → GET safety-limits reflects it after a sync tick (call the sync function directly); while a print is running the pull is deferred; status endpoint lists items.
- [ ] implement `shared_settings_dir()` resolver (env → `--shared-settings` → jobs-root sibling), reload hooks (print_settings, priming, limits → ctrl().set_limits, vision calibration → vision.set_calibration), thread; green; commit.

### Task 3: Camera settings on the operator
- [ ] tests (red): `GET /api/camera-settings` empty → `{}`; PUT stores `.camera_settings.json` (camera ids stripped); frontend lib: `mergeServerCameraSettings(local, server)` server wins per role.
- [ ] implement endpoint + frontend load/save wiring; green; commit.

### Task 4: Console — Settings › Data and access › Shared settings
- [ ] tests (red): `settings_status` row for "shared" (folder + counts); pure `sharedRows(status)` labels.
- [ ] implement panel + row; browser check on the simulator; commit.

### Task 5: Two-operator simulator run + release 0.56.0
- [ ] two `vpi-serve --backend simulated` (ports 8037/8038, separate experiments roots, one shared folder): PUT a feed change on A → appears on B within one tick; B mid-print defers.
- [ ] version, changelog, gates, PR, CI, merge, publish (Matt's go-ahead given for tonight).
