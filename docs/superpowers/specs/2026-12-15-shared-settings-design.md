# Shared settings across computers — design

Date: 2026-12-15. Status: decisions from Matt (2026-12-14): "Auto + safe" sync; share print + priming,
speed limits, calibrations and camera settings. "We need that feature dude."

## Why

Each computer's operator keeps its own copies (`.print_settings.json`, `.priming.json`, `.limits.json`,
calibration files under its experiments root; camera settings in each browser's localStorage). On
2026-12-14 the Mac and the lab PC differed in 30 print settings; the Mac short-shot because of it.

## Facts (probed 2026-12-14, Mac experiments root, which lives in Dropbox)

- Operator files: `.print_settings.json`, `.priming.json`, `.limits.json`, `.vision_calibration.json`,
  `.vision_validation.json`, `.autocal.json`, `.calibrations/` (backlash_a*_*.json, encoder cal,
  placement), `vision_calibrations/cal-*/` (≈5 MB of images + calibration.json/report.json).
- Per-machine (never shared): `.vision_roles.json`, `.vision_ignored_cameras.json`,
  `.vision_science_uid.json` (camera identity), `.remote_access.json`, `.reference.json` and
  `.primed.json` (this operator's MachineMotion session state), `.meteor_*.json`, Meteor host/path map,
  folder paths (`~/.config/vention-printer-interface/paths.json`).
- Both machines resolve the same Dropbox Hot Folder (`code/rfam-web/Hot Folder`,
  `api/app.py resolve_default_jobs_root`).

## Design

**Shared folder:** `<jobs_root parent>/VPI shared settings` (sibling of the Hot Folder, so MetPrint
never sees it) when the jobs root is a real folder; overridable by `VPI_SHARED_SETTINGS` / `--shared-
settings`; off when the jobs root is the install fallback. Dropbox does the copying between machines.

**Items** (a registry; each = files relative to the experiments root + a reload hook):
`print_settings` (`.print_settings.json`), `priming` (`.priming.json`), `limits` (`.limits.json`),
`vision_calibration` (`.vision_calibration.json`, `.vision_validation.json`, `.autocal.json`),
`calibrations` (every file directly in `.calibrations/`), `vision_calibrations` (the `cal-*` folders),
`camera_settings` (`.camera_settings.json`, new — see below).

**Sync = three-way by content hash**, every 5 s in a background thread and once at startup.
For each item: `local` hash, `shared` hash, `base` (hash at the last sync, stored per machine in
`.shared_sync.json`).
- local changed, shared not → **push** (copy to shared, atomic write) + manifest
  `shared/manifest.json[item] = {machine, at}`.
- shared changed, local not → **pull** (copy to local) and run the item's reload hook — EXCEPT while a
  print or macro is running/paused: the pull waits ("waiting for the print to end").
- both changed → the newer file wins (mtime); the loser is kept as `<file>.conflict-<machine>-<ts>` in
  the shared folder; logged.
- Pulled JSON is reloaded through the same bounded loaders as startup (`load_print_settings` →
  `PrintSettings.bounded`, `load_limits`, `load_priming`, `load_calibration`) — never trusted raw.
- First sync when the shared folder is empty: this machine pushes everything (seeds it). When the
  shared folder already has an item and the local has never synced (no base): the shared copy wins
  (pull) — the folder is the source of truth once it exists.

**Camera settings move to the operator:** `GET/PUT /api/camera-settings` stores
`{science: {...}, overview: {...}}` (the objects `lib/overview_settings.ts` keeps in localStorage,
camera IDs excluded) in `.camera_settings.json`. The console reads the operator's copy on load (it
wins over localStorage) and writes it on every change; localStorage stays as the offline cache.

**Console:** Settings › Data and access › **Shared settings**: folder, on/off, and one row per item:
"in sync · last changed on <machine> <time>", "waiting for the print to end", "conflict kept as …",
or "not shared (no shared folder)". The Settings overview row shows the folder state.

## Out of scope

Live mid-print updates; sharing per-machine identity/state; anything beyond Dropbox as transport.

## Verification

Red-green unit tests on the sync engine with two temp folders standing in for two machines + a
shared folder (push, pull, defer while printing, conflict, seeding, bounded reload); API tests for
the camera-settings endpoints and the status endpoint; a two-operator simulator run (two
`vpi-serve --backend simulated` instances on different ports and experiments roots, one shared
folder): change a setting on one, see it arrive on the other.
