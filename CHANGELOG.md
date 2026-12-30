# Changelog

Notable changes to the Vention Printer Interface. Versions follow semantic versioning; each entry
corresponds to a tagged merge to `main`.

## v0.83.0 — 2026-12-29

- Added: Settings → Even lighting. One photo of plain white paper measures how uneven the light on the bed is (left to right, shadows, edge tint), and later science photos are corrected for it. The photo as taken is kept unchanged beside the corrected one.
- Printed powder, marks, and photos that are too bright or too dark are refused, so stray ink is never mistaken for shadow and hidden. Each photo records whether the correction was applied, and why not if it wasn't.

## v0.82.0 — 2026-12-29

- Added: the science camera is locked during a print. White balance, exposure and focus are held at the same values for every photo, so colors and brightness no longer drift between layers. Values saved in Camera settings are used if there are any; otherwise white balance is 4650 K and exposure is set on the first photo.
- Added: each science photo saves the camera values read back, whether each one locked, and the photo's measured color. A value the camera won't report (gain, in the browser) is saved as unknown.
- Added: a warning when the camera refuses a setting, when a photo's color or brightness changes from the print's first photo, or when the photo size doesn't match the bed calibration. The print continues.
- Fixed: saving a science photo no longer freezes the operator. A full-size (5120x3840) save took several seconds, and until it finished nothing else was answered, including the on-screen E-STOP.

## v0.81.1 — 2026-12-29

### Fixed
- **A repeated Meteor error no longer floods the run log.** Meteor re-sends some lines many times a
  second (one overnight run: 2.2 million lines, 24 different messages, a 618 MB `events.json`). The
  run's `events.json`, the live event log, the Health tab and the Meteor page now keep one row per
  different error, with `count` and the last time it was seen (`last_seen_ns` in `events.json`).
  Replaying that run gives a 253 kB file with the same total count.
- **A flood can no longer hide another error.** The operator read errors from a 200-line buffer
  twice a second, and that run filled it 387 times, so a different error in the same burst could be
  lost, for the pause rule too. Every distinct error is now counted as it arrives. The
  pause-on-error rule is otherwise unchanged: every new occurrence still applies it.

## v0.81.0 — 2026-12-22

### Added
- **Head state on every jet pass.** Each confirmed page's `meteor` event in the run's
  `events.json` now carries the head's live drive voltage (`head_v`, "plane:head" → V, read from
  Meteor's calibration) and its latest temperature (`head_c`, from the 5 s health poll). A failed
  read is logged as `head_state_error` and never stops the print. For matching sporadic misfires
  (crosstalk) to the head's state on that pass.
- **Overlap moves toggle** (`jet_trails_spread`, Print settings › overlap moves, off by default).
  On: the printhead pass starts while the recoater is still returning home from the spread, as
  before 0.49.0. It skips the feed-clearance drop, which has to wait for the spread to finish.

### Changed
- **Single-step asks first during a print.** Turning single-step on while a print is running now
  needs a confirmation; turning it off, or using it while paused, does not.

## v0.80.0 — 2026-12-21

### Fixed
- **Science stills no longer drag the green part.** With an overhead camera pose (standard bed),
  the recoater drove from home to the camera pose right after each jet, across the fresh layer at
  the print plane. The build now drops `capture_clearance_mm` (default 1 mm, Print Parameters ›
  camera clearance) after jetting, the still is taken there, the recoater goes on out to the spread
  start over the dropped part, and only then does the build seat back up to the next layer plane.
  The piston now finishes each layer moving up (consistently); 0 turns this off.
- **START keeps the layer height you picked.** Starting a print re-applied the selected job's
  slicer layer height (e.g. 0.1 mm) over the one chosen on the Print page (0.2 mm), so the print ran
  at the slicer's height with no warning. START now restores only the job's layer count.
- **Spits at a 0 mm spittoon.** The printhead never reaches 0 mm during a print, so a spittoon set
  to 0 skipped every auto spit. A spittoon below the printhead home (5 mm) now uses the home, for
  both the move and the spit check.
- **Feed ratio reads the layer height you picked.** Print Parameters compared the printing feed with
  the SAVED layer height, so choosing 0.2 mm on the Print page still showed the 0.1 mm ratio.

## v0.79.1 — 2026-12-21

### Fixed
- **DONE after a print stopped during nozzle maintenance.** Stopping (or faulting) a print while the
  head was parked left the maintenance marked as part of a print: RESUME was gone, DONE was hidden
  and refused, and the axes stayed locked. DONE now shows and works whenever no paused print is
  waiting to RESUME.
- **UNBLOCK at max voltage on a limit between 0.1 V steps.** Meteor stores head voltages in 0.1 V
  steps and rounds half up (bench: 26.65 V set, 26.7 V read back), so the readback check stopped
  the run at 0 bursts, and the head would have sat 0.05 V over its limit. The target now steps
  down to Meteor's 0.1 V grid first.
 — 2026-12-18

### Added
- **Waveform library preload.** On start-up, and with the new **Install library** button (Meteor ›
  Nozzles), every waveform in the shared settings folder's `waveforms/` (with its `.plt`) is
  copied to `VPI waveforms` beside Meteor's cfg and given a free cfg slot, once. A waveform
  already in a slot (same bytes or same id) is skipped; existing slots, including the print slot,
  are never changed. The waveforms stay in the private shared folder, never in this repo.
- **UNBLOCK uses the named waveform** (`unblock_waveform` in `.waveform_specs.json`), falling back
  to the first binary slot, and reports which one it used.
- **UNBLOCK restarts MetPrint by itself when it has to.** Meteor reads cfg slots only at start-up.
  If VPI added slots after MetPrint started, one press first restarts MetPrint (Meteor's own
  shutdown + relaunch, operator on the Meteor PC only), waits for it to answer again, then runs. If
  the restart fails, nothing fires. VPI records its own slot edits rather than the cfg's modified
  time, because Meteor rewrites its cfg on every live voltage change.
- **Fixed: the Setup card's "Choose…" had nothing to add.** It only listed Meteor's own folders, so
  "Add slot" never enabled. It now lists the shared waveform library first, then "From this
  computer…" (pick the `.txt` + `.plt`), then the files already on the Meteor PC. A library or
  computer pick is copied beside the cfg into the slot you typed. A used slot (such as the print
  slot) is refused with its name. New: `GET /api/meteor/waveforms/library`; the install route takes
  `library_name` and `slot`.
- A waveform with no `.plt` takes its levels from its name, and a limit entered as `max_hz` (for
  waveforms whose clock isn't published) stops the inspector asking for a clock.

### Changed
- IDS panel labels say **flow** and **vac** (were "recirc drive" and "vacuum").

## v0.78.0 — 2026-12-17

### Added
- **IDS bridge** (`api/ids_bridge_routes.py`). The ink delivery system GUI on GitHub Pages posts its
  status to `POST /api/ids/bridge` about once a second and gets queued console commands back; acks
  ride the next post. The console reads `GET /api/ids/status` (age measured by the operator, so no
  shared clock) and queues `POST /api/ids/commands`, polling `GET /api/ids/commands/{id}`. A
  command the IDS GUI has not picked up expires after 10 s, one it never answers after 20 s. The
  bridge endpoint refuses remote-access (tunnel) requests. The IDS GUI still runs a command only
  while "Allow printer console control" is switched on there.
- **IDS panel** in the right dock and an IDS status-bar segment: fluid / aux heater temperature,
  vacuum + setpoint, weir, weir overflow, input pump; RUN, STOP, STOP & DRAIN, ALL OFF, setpoints,
  smooth temperature control. Never green; weir overflow up is red (R17 cuts vacuum).

## v0.77.0 — 2026-12-17

### Added
- **IDS look** (Settings › Display › Appearance). It restyles the console after the RFAM Ink Delivery
  System GUI: navy-grey surfaces, a blue accent, green/amber/red status colors, sans labels and
  buttons, numbers in a narrow mono, underlined tabs, cards with a colored top accent, and KPI-style
  value tiles. The layout and features are unchanged. The choice is remembered per browser
  (`?skin=ids` / `?skin=classic` for one visit). Classic stays the default. All of it lives in
  `src/skin-ids.css`, active only under `<html data-skin="ids">`.
- **Settings › Display › Appearance**: Theme (Dark / Light) and Look (Classic / IDS) switches. In the IDS look, labels, tabs and buttons are sans and only numbers are
  mono; card headers are strips with a divider; status values are bold blue; Meteor card sections are
  inset boxes.

### Changed
- **Meteor page is more compact** (either look).
  - Tighter cards, fields and buttons.
  - Each card's explanation sits behind an ⓘ in its corner.
  - Sections inside cards read as rows: label on the left, inputs and actions on the right.
  - Unblock is a row in "Clear nozzles" under Spit and Clean.
  - Mute is one line when nothing is muted.
  - The clean overclock warning starts collapsed ("why?").
- Untracked a `frontend/node_modules` symlink that was committed by mistake in 0.70.0.

## v0.76.0 — 2026-12-17

### Changed
- **UNBLOCK is one press** (Matt: "there are like 20 steps right now"). A single UNBLOCK button
  (Meteor › Nozzles, and the quick-actions bar) parks the printhead over the spittoon, then runs
  5 × 1.4 s bursts with 5 s rests on the loaded binary (2-level) waveform at ~44 kHz (6 % under its
  limit), with each head at its own drive limit. It keeps the 45 °C / unreadable-temperature /
  Meteor-error stops and the full restore. The hand-tuned presets and fields now fold under
  "Advanced". New route: `POST /api/meteor/unblock`.

### Fixed
- **Load waveform works.** The old "Choose…" list only showed files already in Meteor's install
  and current waveform folders, so library waveforms elsewhere never appeared. "Load waveform…"
  takes the `.txt` (and its `.plt`) from your computer, copies them to a `VPI waveforms` folder
  beside Meteor's cfg, and points the first free cfg slot at them. MetPrint needs one restart to
  load the new slot. New route: `POST /api/meteor/waveforms/install`.
- The "voltage wasn't put back" banner no longer flashes while a run is in progress.

## v0.75.0 — 2026-12-17

### Added
- **Waveform inspector** (Meteor › Setup). For every waveform slot in Meteor's cfg it shows the
  grey levels (from the `.plt` palette), the drop size and levels in the file name, the clock
  period (SCLK), the highest firing frequency, `900000 / (SCLK ns × 96 × (levels − 1))` kHz
  (Xaar's formula), and the sub-pulse rate. The clock periods come from a local list,
  `.waveform_specs.json`, synced through the shared settings folder and never kept in this repo.
  An unknown waveform asks for its clock. It also flags a waveform made for the other drop size,
  and a palette that disagrees with the file name.
- **Overclock checks, explained.** A frequency above the print waveform's limit gets a red note
  saying what is wrong, why (each fire plays the whole waveform), what it means (the head flags
  overclocking and may skip fires, so you can get fewer drops, not more) and what to do (a
  one-click "use the limit"). This covers CLEAN, the spit/tickle frequency and the Jet & clean
  window. Running above the limit anyway needs an explicit confirm (`confirm_overclock`). A plain
  spit at the base frequency only warns. The quick-clean default is now 7 kHz (was 10 kHz).
- **Unblocker** (Meteor › Nozzles): bursts of spits on every nozzle over the spittoon, to clear a
  blocked nozzle plate.
  - Presets by waveform slot: R1 = print waveform at 7.0 kHz with stepped voltage; R2 = a 2-level
    library waveform at 44 kHz; R2b = 3-level at 22 kHz; R0 = control.
  - Bursts are sized in seconds (at most 65,535 fires per spit). Voltage steps run from the print
    voltage to 23 V, 25 V and the head's drive limit; the operator advances each step. The ink
    estimate is shown before Start, and the operator must confirm the ink supply is flowing.
  - It refuses a frequency above the waveform's limit. It checks the head is over the spittoon
    before changing anything. It stops at 45 °C, on an unreadable head temperature, or on any new
    Meteor error.
  - Head voltage (saved to disk first), spit frequency and the print waveform are all put back
    however it ends. A failed voltage restore leaves a Restore banner.
  - The axes and print start are locked while it runs.
- **Agitate**: idle tickle at 5 kHz or less (Xaar's heat limit), to keep the ink in the nozzles
  moving.

All of this was built and tested against the simulator and a fake MetPrint; nothing has run on the
printhead yet.

## v0.74.1 — 2026-12-17

### Fixed
- **Runs page still slow on the lab PC.** The stills grid decoded up to 24 full-resolution
  lossless science stills per run. `GET /api/vision/runs/{run}/file?thumb=1` now serves a
  <=480 px JPEG (made once, cached under the run's `vision/.thumbs/`; not cached on a read-only
  drive) and the grid loads them lazily; the lightbox still opens the full-resolution still.
- The run list read every run's whole `telemetry.csv` (10 Hz) to compute its duration; it now
  reads the first row and the file's tail (same values on real runs).

## v0.74.0 — 2026-12-17

### Fixed
- **Auto-spit fired on an unhomed printhead.** With auto-spit left on and the MachineMotion powered
  off overnight, powering it on made the incremental drives read ~0 mm, which is the spittoon,
  while the head sat at 250 mm, and auto-spit fired. Spits that must be over the spittoon (idle
  auto-spit, manual spit/clean with no print running) now refuse until the printhead has been
  homed since power-on ("printhead not homed since power-on — home it first"). Print-driven spits
  are unchanged (the print homes the printhead in its setup; the controller marks it homed ~1 s
  later, which would otherwise fault the first prime). Jet & clean's JET/CLEAN (anywhere) still
  work on an unhomed head, and its head readout stays visible; `at_spittoon` is false until homed.

### Added
- **Nozzle maintenance locks the axes.** While parked for maintenance (with or without a print),
  `/api/motion/move`, `/api/motion/home`, backlash sessions, park macros and spit/clean `park`
  return 409 until DONE / RESUME. `/api/motion/stop` is never blocked. Control's jog/home buttons
  and the quick-actions bar grey out with the reason.
- **NOZZLE MAINTENANCE / DONE in the quick-actions bar** (Print, Priming, Control, Meteor) when no
  print is running. The Print page's command strip keeps only the during-a-print button.

## v0.73.1 — 2026-12-16

### Fixed
- **Runs page froze the console on long prints.** The selected run's motion log was parsed eight
  times on every screen update and every sample was drawn (a 1 h print is ~36k samples per axis):
  with an ~80 min test run the browser was blocked 10.5 s of every 10 s. It's now parsed once per
  run/metric/axis choice and the charts draw at most 1,200 points per axis (each stretch's low and
  high kept, so spikes still show): 0 ms blocked on the same run.

## v0.73.0 — 2026-12-16

### Added
- **Nozzle maintenance with no print running.** NOZZLE MAINTENANCE (Print, and the Jet & clean
  window) now also works when no print is running: heater off, printhead to the maintenance
  position from the saved print settings. **DONE** returns the head to where it was. Starting a
  print or a park macro is refused while the head is parked. During a print it works as before
  (RESUME ends it). API: `POST /api/print/maintenance/end`.
- Jet & clean window: a collapsible "Maintenance & auto-spit" section (closed by default, remembered)
  with the maintenance button and the idle auto-spit switch (every N s, count per nozzle; spits
  only while the head is stopped over the spittoon and no print runs). While the head is parked
  for maintenance, the banner and DONE stay visible even with the section collapsed.

### Changed
- **Science prints photograph the bed before the first printed layer.** With post-jet stills on
  and a capture position set, printed layer 1 now stops at the capture position for a still of
  the precoated bed, then the build drops, the recoater goes out to 950, the feed rises and it
  recoats, as every later layer already did (each previous post-jet still). The still is tagged
  to the last precoat layer (no printed-layer number).
- Renamed in the UI to **RFAM Printerface**: browser title, top bar, offline page, installed-app
  name, remote login page, RFAM Suite card ("Printerface") and the README heading. The repo, URL,
  `vpi-*` commands, Python package and `VPI_*` settings keep their names for now.

## v0.72.0 — 2026-12-15

### Added
- **Jet & clean in the sidebar.** The window's ⇥ button docks it in the right sidebar (machine
  monitor), ⇱ floats it again; the choice is remembered.
- **RFAM Suite "Relay to the lab PC" setting** (`VPI_RELAY_LINK`, a file). On any computer other
  than the lab PC, pick the lab's `VPI remote link.html` in Dropbox: that computer's operator
  then forwards everything to the lab PC through its remote access (logging in with the passcode
  saved by `vpi-serve --save-passcode`), so its console drives the lab printer and Meteor.

### Changed
- Jet & clean values (jet count, clean time, frequency) are saved as you type, so closing the
  window keeps them; the Meteor tab's spit & clean card starts from and saves the same values.
- Print › Nozzle spitting: one setting per line (label, box, unit), section headings for
  "Prime before a pass" and "Keep wet between layers", notes on their own line.

### Fixed
- An operator that never ran a remote-access tunnel no longer writes "Remote access to the lab
  PC is off" into its link file when it shuts down (it could overwrite the lab PC's live link).

## v0.71.0 — 2026-12-15

### Added
- **Jet & clean window.** A nozzle button in the top bar opens a small floating window: a big
  JET button with a jet count (per nozzle), and CLEAN with a time (s) and frequency (Hz), plus
  STOP while a clean runs. It fires wherever the printhead is stopped, for maintenance: no
  spittoon check and no confirm. The head's position is still logged with every jet and clean.
  Refused while a print is printing; a paused print (or NOZZLE MAINTENANCE) is fine. Drag it by
  its title; near the right edge it snaps there. Counts are remembered.
- API: `anywhere` on `POST /api/meteor/spit` and `/api/meteor/clean`.

## v0.70.0 — 2026-12-15

### Changed
- **Spit and prime settings in the print settings panel.** Routine parameters › "nozzle spitting
  & purge" now holds the prime before a pass (spit count × 1–10 repeats, spits apart) and the
  keep-wet spits between layers (count, every N s), next to the purge dwell, frequency and
  position. They save, load and download with the other print settings. Before, they were only
  on the Print page's start card, and only with Meteor control on.

## v0.69.0 — 2026-12-15

### Added
- **Nozzle maintenance during a print.** Print › NOZZLE MAINTENANCE, any time a print runs: a
  jet pass in flight finishes (its page confirmed printed) first, otherwise it stops at the end
  of the current move; then the print pauses, the heater goes off, keep-wet spits stop and the
  printhead parks at the maintenance position (250 mm, Print settings › printhead). RESUME primes
  at the spittoon (spit count × repeats, Meteor control), returns the head to where it was and
  carries on. ABORT and E-STOP work as always.

## v0.68.0 — 2026-12-15

### Added
- **Nozzle spitting card on Print** (with Meteor control on), all spit settings in one place:
  - *Prime before a pass*: N spits per nozzle × **1–10 times**, X s apart, when (every pass /
    every layer / every N layers) — new: repeats, so you can jet 2–3 times before the pass.
  - *then wait* (the old purge dwell): flagged when it's not 0, since the nozzles sit idle.
  - *Keep wet between layers*: its **own spit count** (new, default 1500) every N s.
  - Where the spittoon is (set with Meteor › Set spittoon).

## v0.67.0 — 2026-12-15

### Added
- **Interlayer spits keep the nozzles wet.** With Meteor control on, after each layer's last pass
  the printhead waits over the spittoon (not at home) and spits the spit count (1500 by default)
  every 2.5 s ("…and again every N s" under Prep spit; 0 = off) through the whole layer change,
  until the next page is armed. Never between "trigger page" and the page confirmed (an
  in-flight spit finishes before a page arms), never away from the spittoon (stopped, ±2 mm),
  never moves the head. The prep spit before each page is unchanged.

## v0.66.0 — 2026-12-15

### Added
- **"Send Image X to Meteor now"** on Print › Placement: writes the selected job's Image X to Meteor
  immediately (the same value print start sets) and shows what Meteor reads back.

## v0.65.0 — 2026-12-15

### Changed
- **Every job is centered automatically.** Once placement is calibrated (the ruler), VPI sets
  Meteor's Image X for the selected job at each print start — no switch, no button, no typing
  it per job in MetIndustrial (Y stays as set there). Not calibrated: the job prints at Meteor's
  current Image X. Meteor's Setup window must be closed when a print starts (it refuses changes
  while open; the start says so). The ruler still prints at whatever Image X Meteor has and
  measures from it.
- **A page wider than the bore no longer blocks the print.** It's blank margin around a smaller
  part (the GT logo: a 34 mm part on a 110 mm page); the Print line warns instead.

## v0.64.0 — 2026-12-15

### Fixed
- **A paper print (the placement ruler, paper tests) sends the printhead home after a Meteor
  fault.** A Meteor failure (e.g. the page never reported Printed) stopped the print with the head
  left out over the bed. Paper prints move only the printhead, so it now goes home. Motion faults
  (e-stop, limits) still stop dead, and powder prints are unchanged.

## v0.63.0 — 2026-12-15

### Fixed
- **A ruler that printed can be read even if Meteor never reported it.** Meteor can print the
  page yet leave it 'ReadyToPrint', and 0.61.0 then blocked saving. The warning stays, with
  "The ruler is on the paper · read it anyway".

## v0.62.0 — 2026-12-15

### Fixed
- **The placement ruler prints every time, not just the first time.** Every ruler wrote its page
  as `PLACEMENTRULER_Page1_Clr1.tif`; MetPrint's hot folder groups pages by file name, so from the
  second ruler on it found several groups called PLACEMENTRULER and refused to print. Now there is
  one ruler job per ruler revision (`PLACEMENTRULER_R2`), reused on every print; it is only
  rewritten when the ruler drawing changes, and older rulers (VPI's own only) are removed.

### Changed
- **VPI never changes Meteor's Image X/Y.** They are set in MetIndustrial (Setup › X/Y Axis);
  VPI reads and shows them. Gone: "set Meteor's Image X at print start", "Set Meteor's Image X
  now", and the ruler writing its own Image X (it put it back only on save/cancel, so a failed
  ruler left Meteor changed). The ruler now prints at Meteor's own Image X and measures from it.
  The Print page says where the part lands at Meteor's Image X and which Image X would put it
  where planned.

## v0.61.0 — 2026-12-15

### Fixed
- **A ruler print that failed says so.** Step 2 ("read the ruler") showed as soon as the print
  started, so a print that faulted before jetting (seen in the lab: the scheduled spit was
  refused because the spit position wasn't reachable, so the head never moved) still asked for a
  reading. It now shows the print's reason, blocks saving, and offers "Print another ruler".

## v0.60.0 — 2026-12-15

### Fixed
- **Print settings stick.** The Print form and Routine parameters lost edits two ways: a reload
  (a connection blip, or picking a job) replaced unsaved edits with the operator's copy, and a save
  sent the form's whole plan, so an older copy could put back values saved elsewhere. Both forms
  now save only the fields that changed, and a reload keeps unsaved edits on top of the operator's
  plan (a field the operator changed meanwhile, like a job's layer count, keeps its new value).

## v0.59.0 — 2026-12-15

### Changed
- **Spit 1500 per nozzle at each purge window by default.** It only fires under Meteor control,
  over the spittoon (the purge position; set it with Meteor › "Set spittoon" with the printhead
  over it). A saved plan keeps its own count, and 0 still turns spitting off.

## v0.58.0 — 2026-12-15

### Fixed
- **The placement ruler prints right way up, and its reading no longer depends on print direction.**
  The machine prints pages rotated 180°, so the first paper ruler came out upside down and a
  reading taken from it would have been 7 mm off: the ruler's 0 sat 85 mm from one end of the page
  and 92 mm from the other. The ruler's 0 is now in the exact middle of the page (184 mm, 12 mm
  margins), and the drawing is stored rotated so it prints with −80 on the left. A placement saved
  from an upside-down ruler should be measured again.
- **Saving a placement calibration turns on "set Meteor's Image X at print start".** Before, the
  calibration was saved but not used until that box was ticked, so Print kept saying "Meteor's
  Image X differs". It can still be turned off.

## v0.57.0 — 2026-12-15

### Fixed
- **The step-by-step Priming page follows the flipped bed layout.** Its moves used motor 1 as the
  build and motor 2 as the feed and the standard recoater positions, so in flipped they would have
  moved the wrong pistons. Now (flipped) the build is motor 2, the feed motor 1, the recoater
  spreads between the measured flipped positions (a move whose position isn't measured can't run),
  the "recoater is past the feed" check uses the flipped start, and the pistons are labelled by role.
- **A flipped paper test only needs the jet end.** Paper mode moves only the printhead, so it no
  longer asks for the spread, camera or heater positions.

## v0.56.0 — 2026-12-15

### Added
- **Placement ruler: a one-click placement calibration.** Settings › Calibration › Placement in
  the cylinder › **Print ruler**. Tape a sheet of paper over the build cylinder, and the console
  prints a numbered ruler on it in paper mode (only the printhead moves; your print settings aren't
  changed). Tap the number in the middle of the cylinder (and, if you like, the number at each
  edge to double-check it) and save. The ruler's 0 is where the console currently centers jobs, so
  a reading of 0 means placement is already right.
- **Placement is saved per bed layout** (standard, flipped). Calibrations saved before this
  release are the standard bed's. A flipped print with automatic placement on can start once the
  flipped bed has its own placement.

### Changed
- The older placement methods (jog to the edge, correct from a measured print, type a number) are
  under "Other ways". Meteor's Image X and the selected job are put back after the ruler.
- American spelling in the placement screens ("center", "centered").

### Fixed
- A paper print's layer counter counted precoat and postcoat layers that paper mode never prints
  ("layer 1/4" for a one-layer ruler). It now counts only the printing layers.

## v0.55.0 — 2026-12-15

### Added
- **Shared settings across computers.** Print settings, priming, speed limits, calibrations
  (placement, encoder, backlash, camera calibration) and camera settings now live in one shared
  folder in Dropbox — `VPI shared settings`, next to the Hot Folder, so every computer finds it with
  no setup. Each operator sends its changes within a few seconds and takes other computers' changes
  automatically, **never during a print** (they apply when it ends). If two computers change the
  same thing, the newer change wins and the other is kept as a backup file in the shared folder.
  Adopted settings go through the same safety bounds as at startup. Camera identity (which camera
  is which), Meteor host/path map, folder paths and machine state stay per computer.
- Camera settings (resolution, frame rate, exposure…) are kept on the operator instead of in each
  browser, so every browser uses the same ones.
- Settings › Data and access › **Shared settings** shows the folder and each item's state, with a
  Sync now button. `--shared-settings <folder>` / `VPI_SHARED_SETTINGS` overrides the folder; `off`
  disables sharing.
- **Print settings as a file.** Routine parameters › **Save settings…** downloads the current print
  settings; **Load settings…** reads one (a saved file, or the `print_settings.json` now written into
  every run folder — so every run's zip carries its settings), lists exactly what changes, and applies
  it on confirm through the same safety bounds as any edit.

## v0.54.0 — 2026-12-14

### Added
- **Flipped bed layout (prototype, off by default).** Routine parameters › bed layout › flipped
  makes the LEFT cylinder (motor 2) the build and the middle one (motor 1) the feed: the recoater
  spreads right to left, the build drops the next layer right after the spread (so the recoater's
  return clears the fresh layer), and the printhead jets only over the left cylinder while the
  recoater heads home — a much shorter printhead pass. Science stills are taken at the start of the
  next layer with the camera moves at the recoater's speed limit; the heater sweeps its own
  positions over the left cylinder. Measure the spread start/end, camera pose and jet end by
  jogging; a flipped print won't start until they're set. Priming, the powder budget, layer
  accuracy and the primed-bed capture follow the build/feed roles; piston max values swap with
  them. The Print page shows a FLIPPED BED badge. Standard printing is unchanged.

## v0.53.0 — 2026-12-14

### Fixed
- **Priming step by step moves the recoater out of the way before any powder is poured.** The
  recoater homes on the far side of the feed piston, and its first move to the start came in the
  Thick precoats step, after Load powder, so it could push the poured mound off the printer. The
  move "Recoater to start (past the feed)" is now the first move of Open feed cavity. Load powder
  checks the live recoater position: unless it is homed and at the start target (within 0.05 mm) it
  shows "Don't pour yet" with the move to run, and "Powder loaded" stays disabled. The move follows
  the `level_recoat_start_mm` setting, so a flipped bed layout keeps it on the right side. The
  automatic routine already parked the recoater before its powder pause; that is unchanged.

## v0.52.0 — 2026-12-14

### Added
- **Settings › Machine › Speed limits.** Every jog and print speed is clamped to a per-axis limit,
  but there was no way to change it since the first UI (a recoater speed of 250 snapped back to the
  200 default). The new section lists max speed and acceleration for the recoater, printhead, build
  and feed pistons, each with its hard cap; Save sends only what changed. Locked while a print runs.

### Fixed
- **The recoater can be set up to 400 mm/s.** Its hard cap was 300 mm/s. The printhead gantry keeps
  its 300 mm/s cap; the default limits are unchanged (200 mm/s for both gantries).

## v0.51.0 — 2026-12-14

### Added
- **The Print page warns when a phase feeds less than 2x its build drop.** At 1:1 the powder the
  blade carries past the cylinder leaves the build short: 0.4 mm feed per 0.4 mm thin-precoat drop
  short-shotted layers 1-2 until the 4x printing layers caught up around layer 5-6. Each offending
  phase gets a line under the powder budget ("feed at least X mm") and a line in the START
  confirmation. Postcoat (no drop) and paper mode are exempt.
- **Routine parameters name what each feed is for.** "precoat feed" read like priming's thick
  precoats; the rows are now "thin precoat · layers × build drop", "thin precoat · feed per layer"
  and "printing · feed per layer", and each feed shows its ratio to the drop it feeds
  ("2.5× the 0.6 mm drop", or "too little, feed ≥ 1.2" in warning colour).

## v0.50.0 — 2026-12-14

### Fixed
- **Tall jobs pause for a feed refill instead of stopping.** The feed piston holds about 84 mm and
  priming spends ~23 mm of it, so a 25 mm job at 3-4x feed can't fit in one fill. When the powder is
  about to run out, the print parks the recoater, lowers the feed to its max travel
  (`feed_piston_max_mm`) and pauses: fill the feed to flush, level it, then Resume. A job that fits
  in one fill runs unchanged. The print stops only if even a full feed can't supply one layer.
- The powder line on the Print page says how many refill pauses the job needs instead of "stops
  after layer N", and the paused print shows the refill instruction next to RESUME.
- Priming's "paired to job" fill is capped at the feed's max travel instead of 145 mm.

## v0.49.0 — 2026-12-14

### Fixed
- **The feed piston drops clear of the printhead before every jet pass.** After a printing layer's
  spread finishes, the feed drops **Feed clearance** (default 0.5 mm, 0–5 mm, in Routine parameters)
  so its powder sits below the jet path; the next layer's feed-up adds it back, so the net feed per
  layer is unchanged. The printhead now waits for the spread to finish (about 9 s per layer when no
  spit or PD park already waits there). 0 turns it off and restores the concurrent spread + jet.
- **A job sliced on the 0.1 mm grid now sets the print's layer drop**, not just its layer count.
  Recent jobs are sliced at 0.1 mm while the print could still be set to another drop; an off-grid
  slicer height (e.g. 0.3013 mm) still leaves the operator's drop alone.
- **Science stills no longer add a fixed hold.** The print already waits at the capture pose until
  each still is stored (10 s timeout), so the extra "capture hold" dwell (1-2 s per still, up to three
  stills per layer) is gone, along with its Routine parameters field. Older saved settings still load.

## v0.48.0 — 2026-12-11

### Fixed
- **Priming now settles the build piston downward.** After raising the build piston to the top,
  priming drops it a little (**Settle drop**, default 1.0 mm, 0–5 mm, in Priming › Parameters ›
  Pistons) so it is already loaded in the direction every print layer drop moves. Before this,
  priming ended with the piston going UP and the print's first precoat dropped it DOWN: the
  direction flip shifted the print plane ~1 mm and short-shotted the first precoat. The first thick
  precoat feeds the extra depth, and the powder total on step 1 includes it. Step-by-step step 2 now
  has both moves.
- **Imaged layers stay on the build piston's downstroke.** With science captures on, each printing
  layer used to drop 0.1 mm extra and come back up 0.1 mm (a 2026-09 "up-seat"), reversing the
  piston every layer. The plane repeats as long as the piston never reverses, so that up-seat is gone:
  every layer is one downward drop. (`build_backlash_mm` > 0 is still the opt-in up-return.)
- **Every job is queued centred across the print bar.** The console now tells Meteor
  `yoffsetmode: "centre"` with each job instead of relying on its default, so no MetPrint setting can
  top-align a page (top-aligned pages land at a height that changes with the page size).

## v0.47.0 — 2026-12-11

### Added
- **Head drive-voltage limit (29 V per ASIC).** The Xaar Aquinox manual gives each ASIC's drive
  voltage as head voltage + row offset (`HeadVoltageAdj`) + ASIC trim (`VoltageTrim0–7`), and says it
  must never exceed 29 V. VPI now works this out from Meteor's cfg:
  - Meteor › Waveforms caps each head's voltage at the highest safe value (e.g. 26.6 V for the lab
    head: row 1 runs +2.125 V offset +0.25 V trim) and refuses a save above it.
  - Live voltage changes (calibration) are refused when they'd go past the limit.
  - The Print page shows a red warning, also in the start confirmation, when the saved voltage is
    already over; the operator log notes it at print start.
  - Runs marks a print whose heads ran over the limit.

## v0.46.0 — 2026-12-11

### Added
- **Edit page: drag boxes where you want them.** On the Meteor tabs, Print, Control and Runs, press
  ✎ Edit page: boxes wiggle and drag between columns (Runs: up/down); the arrangement is remembered
  per page on this computer. Reset to default puts it back. Built on dnd-kit (scrolls while
  dragging, keyboard works).
- **Quick actions:** Home recoater and Stop motion (soft stop, not E-STOP; works whenever a
  controller is connected, and asks first during a print). Heater off, Cancel clean and Clear fault
  appear only when they apply. In Edit page, untick a quick action to hide it on that page.

### Fixed
- **Park & spit could fire while the printhead was still travelling.** Right after a move was
  commanded, one early "complete" reading (the MachineMotion can report complete before the drive
  starts, or a poll that never checked the axis) dropped the axis from the controller's watch list,
  so it read "stopped" for the whole move. The spit interlock then fired as soon as the moving head
  came within 2 mm of the spittoon. A commanded move now counts as moving until a real reading says
  complete, the move is at least 0.3 s old, and the position has stopped changing — for every
  reader (spit/clean interlock, auto-spit, relative jogs, reference-without-homing).

### Changed
- **Balanced default layouts.** Columns were hand-placed and lopsided (Meteor › Printing 475 vs
  1,224 px; Nozzles 1,391 vs 3,055; Heads 457 vs 1,806). Defaults are now set from measured
  heights (Printing 879 │ 865 px).
- **Meteor › Nozzles › Mute folds to one line per head** saying what is muted (2,925 → ~1,150 px).
- Control's "axes" and "operations" sections are one board.

## v0.45.0 — 2026-12-10

### Changed
- **Control: both gantries' jog buttons read ◀ then ▶.** The recoater's were drawn ▶ then ◀ because the toward-home button always came first, and the recoater homes right. Wiring is unchanged: on the recoater ◀ moves away from home (+) and ▶ moves toward home (−) (`gantryJogButtons`).
- **Meteor is 4 tabs around what you do: Printing, Nozzles, Heads, Setup.** Printing is the default.
  - **Printing:** live printing, plus the job queue.
  - **Nozzles:** clear nozzles (spit / clean / auto-spit), mute, coverage and missing nozzles.
  - **Heads:** health, plus head power and tickle.
  - **Setup:** waveforms, head voltages, encoder vs gantry, system, outputs.
  - The same 104 controls before and after. Old tab names map to the new ones (`meteorTab`).
- **Placement in the cylinder:**
  - The one-time calibration moved from Print to **Settings › Calibration › Placement in the cylinder**. It is written as plain steps: jog the nozzle line over the cylinder's front edge, press "That's the edge", and optionally check on paper and correct. "Correct after a test" and "Type it in" are under "Other ways".
  - Print shows one line ("centred · 19.5 mm in · Meteor matches"), with the per-job controls folded under "change for this job".
  - The Settings row shows "Calibrated · 355 mm" or "Not calibrated".

### Added
- **Quick actions on Print, Priming, Control and Meteor:** Spit ×N, Clean T s, Park at spittoon, Home printhead.
  - Spit and clean park the head first and go through the normal spittoon interlock.
  - The strip is locked during a print.
  - The count and clean time are the values the Meteor › Nozzles card last used (remembered in this browser).

## v0.44.0 — 2026-12-10

### Added
- **Jet page 2 on the return pass (experimental, off by default).** With Meteor control and an even number of jet passes, Print › speeds and positions › "page 2 on return" jets each odd page while the printhead comes BACK (end → start). Before, it made an empty return and then another outbound stroke. The job is started on Meteor `bidirectional=1, firstscanforwards=1`, which overrides Meteor's own setting (off today) for that job only. The reverse page is triggered by a software product detect while stopped at the far end (default), or not at all ("no trigger (continue)"). Meteor's documentation doesn't say which one it needs, so the paper test decides. The printhead goes home once, after the last pass. Validation refuses it without Meteor control or with an odd number of passes.
- **Paper test before using it on a part:**
  1. In Meteor's settings, check that printing follows the carriage encoder (`PrintClock=0`), not an internal clock. A 2024 backup of the settings shows an internal clock.
  2. The start acknowledgement shows bidirectional printing is on.
  3. Print an asymmetric page 2 (an "F" plus a ruler). It must not be mirrored and must line up with page 1. Tune Meteor's Reverse pass X adjust if not.
  4. Try both trigger settings; keep the one that prints page 2 in the right place.
  5. Run 3 layers × 2 pages. Every layer goes out then back, and a missed page still faults.

## v0.43.0 — 2026-12-10

### Added
- **Paper mode (Print → "paper (printhead only)").** For printing on paper, the print moves **only the printhead gantry**: no build-piston drop, recoater, feed, heater or recoater camera. It runs only the printing layers (no precoats or postcoat) and needs no primed bed or feed powder; a paper print also leaves an existing primed bed unused. Each layer still runs the same spit window → page trigger → jet → Printed confirm → return as a powder print, so Meteor control works the same. The jet-pass loop is now one shared helper (`_jet_passes` / `jetPasses`) used by both. The Print page's Prime step reads "not needed on paper", Start is no longer blocked by the bed, the heater switch is disabled, and the start confirmation is a short paper summary. Checked on the simulator: only the printhead moved, and the pistons and recoater stayed put.
- **Idle auto-spit (Meteor › Operate › Clear nozzles).** While the printhead sits parked over the spittoon and no print runs, the operator spits N per nozzle every T seconds (5–3600 s) to keep the nozzles wet. It never moves the head. Each spit goes through the same interlock as a manual spit (head known, stopped and over the spittoon), and it never fires during a print or a clean. The row shows why it is waiting. The setting is saved in `.meteor_auto_spit.json` and survives an operator restart. API: `GET/PUT /api/meteor/auto-spit`.
- **Prep spit before each layer, now on the Print start card.** With Meteor control on, the print already spits over the spittoon right before each page is triggered; the count was hidden in a fold. "Prep spit N per nozzle" now sits on the start card, and its wording follows when it fires (before each layer / each jet pass / every Nth layer, from the purge schedule).

## v0.42.2 — 2026-12-10

### Fixed
- **Priming is less crowded.** Measured on the simulator at 1440 px: the live strip went from 182 px to 111 px and the body from 737 px to 606 px.
  - Each strip cell now shows one short status ("not homed", "need 27.6 mm"), with the full explanation in its tooltip.
  - The strip no longer repeats the primed bed; the side card shows it.
  - The state cell appears only when it has something to say (running, paused, not connected, or a button). A plain "ready" no longer takes a row.
  - The side "Automatic routine" card is gone. It repeated the Automatic mode switch, which has Run priming and Abort, and Abort also appears in the strip while a routine runs.
  - One 20 px gap between blocks, and roomier step rows and parameter rows.

## v0.42.1 — 2026-12-10

### Fixed
- **Only the Home button says Home.** The gantry jog buttons were labelled "◀ home" / "home ▶", which read as Home but only jog one step toward the home end. They now show the step ("◀ 10 mm" / "10 mm ▶"), with the arrows still pointing at each axis's real home side. The real Home button, an unlabelled ⌂, now reads "⌂ Home" on Control and Settings, and Priming's recoater jog uses the same labels.
- **Job → Priming → Print, in that order.** The Job page's next button ("Configure → prime → start on Print →") went straight to Print, skipping Priming. It is now "Next: prime the bed →" and opens Priming; Priming's "Go to Print →" finishes the sequence. The order comes from one place (`BUILD_SEQUENCE` / `buildNext`), the same list the Build tab group shows.
- **Fewer MetIndustrial error lines during a Meteor-controlled print.** These were harmless.
  - MetIndustrial refuses swath details for a non-scanning job ("…can only be called on a queued scanning job") and logged that after every confirmed page and every Live tab poll. The refusal is now remembered per job and Meteor is asked once.
  - The end-of-print delete was sent after Meteor had already moved the finished job to its history ("JobId '…' only exists in the print history"). It is now sent only while the job is still queued, or when the queue can't be read.

## v0.42.0 — 2026-12-10

### Added
- **Every print now records the head setup it ran with.** At Start, VPI reads Meteor's cfg and saves to the run's metadata (`meteor_heads`), for each printing head driver:
  - the waveform file and its palette (the grey-level-to-head-data mapping in the `.plt` beside it);
  - the head voltage, each channel's trim, and the resulting channel voltages;
  - the cfg path and when MetIndustrial last saved it, plus the tickle frequency.

  The Runs page shows it on the run, e.g. `HDC 1:1 · GC44-Aquinox6-7LCB · 27 V (29.1 / 29 / 28.6 / 28.4)`, so paper and part tests can be compared by waveform and voltage. It records what MetIndustrial has saved: a change still open in its Setup window isn't seen. Runs from before 0.42.0 show nothing here.

## v0.41.2 — 2026-12-10

### Fixed
- **Prints with Meteor control on no longer fail at "queue job on Meteor" with `AddPrintJobReq -> FileExist`.**
  - **Cause:** on the lab, MetIndustrial's hot folder is the same folder VPI's jobs live in, with subfolder search on. MetIndustrial has already indexed every job there, so it refuses a job added by full path ("already in the HotFolder").
  - **Fix:** when MetIndustrial answers FileExist, VPI queues the job by its hot-folder group name instead (`PASSTEST_ORDER_Page1_Clr1.tif` → `PASSTEST_ORDER`), with the same job id and pages. A job outside the hot folder is still queued by full path.
  - **Duplicate names:** MetIndustrial searches subfolders, so a group name in more than one folder (for example a copy under `_archive`) is ambiguous. VPI refuses to start then, and names the other folders, rather than letting MetIndustrial pick one.

## v0.41.1 — 2026-12-10

### Fixed
- **A print with Meteor control off no longer starts without a warning.** When the Remote API is connected but Meteor control is off, VPI only moves the gantry and never queues the job in MetIndustrial, so nothing jets. The switch is in the collapsed "speeds and positions" drawer, which made this easy to miss. Now:
  - the Start card shows a warning with a **Turn on Meteor control** button;
  - the start confirmation repeats the warning;
  - the Meteor status line in "job → motion" turns amber.

## v0.41.0 — 2026-12-10

### Added
- **Printing without the PD sensor: a software product detect at a fixed park.** With Meteor control on and page trigger "software PD at the park", every jet pass:
  - moves the printhead to the **PD park** (a new print setting; blank = printhead start) and waits there;
  - fires the product detect from VPI only if the printhead is referenced, stopped and within 0.25 mm of the park, and otherwise faults instead of printing in the wrong place;
  - logs the gantry and encoder position at each trigger to the run.

  Every pass is then counted on the encoder from the same known position, with no sensor. Before this, a software PD fired wherever the carriage happened to be (home, the purge spot, or the multipass return), so passes could start from different places.
- **Multi-page layers under Meteor control.** A job with several pages per layer (one per jet stroke) now queues every page and prints one per jet pass, confirming each pass's own page. Jet passes must match the job's pages per layer, and a mismatch refuses the print at Start. Before this, these jobs had to print from the hot folder.
- **Placement under software PD.** Image X is counted from the park: Image X = (cylinder edge on the gantry − park) + the part's position.
  - **Measuring the edge:** jog the nozzle line over the cylinder's leading edge and save. Or use a software-PD print you have, a test-print correction, or type it in.
  - **Switching modes:** the edge position and the PD-sensor distance are derived from each other once the PD sensor's position is known, so switching modes keeps the calibration.
  - **Run-up warning:** the card warns if the image would start before the gantry reaches print speed.

### Changed
- **Removed:** the "Meteor control needs one jet pass" rule. Validation instead checks that a software-PD park sits before the end of the jet pass.

## v0.40.0 — 2026-12-10

### Changed
- **Priming page rebuilt around what you need to see first** (layout: the 2026-12-10 priming mockup). Nothing was removed.
  - **Live strip at the top:**
    - Feed powder: what's in the feed against the need, as a bar with a "need" mark.
    - Feed, build and recoater positions, with homed/not homed. Before, these were only in the dock.
    - The primed bed: for this plan, other plan, used or not captured.
    - The routine's state, with Resume / Capture / Abort.
  - **Powder alert:** when the feed is *verified* short, a full-width red alert says how much is needed and jumps to Open feed cavity. An unhomed feed is "not verified", never a red alert.
  - **The six steps run across the top**, each with its live result, for example "feed at 0 mm · target 50 mm" or "primed for another plan". This replaces the left column, so the current step gets the width.
  - **One move per row:** what it does, where that axis is now, the target, and Run. Back and Next sit inside the step card.
  - **Amount reads as a sum:** print feed + thick precoats + margin = fill depth, then "Set feed cavity to N mm".
  - **The parameters are open and grouped** (pistons · thick precoats), with units. The automatic routine and the primed bed sit beside every step instead of below the fold.
  - **An Automatic mode** lists the routine in the operator's real order: build up, feed up to flush then down to the cavity, recoater to the start, pause for powder, the thick precoats, then capture. Run priming and Abort are right beside it.

## v0.39.1 — 2026-12-10

### Fixed
- **"Up to date" now checks GitHub.** The console compared the operator only with the page showing it. A page the operator serves itself (such as the lab PC's own page, or `localhost:8020` through the relay) is never behind itself, so a 0.37.0 PC said "up to date" while main was 0.38.3. The console now also reads the latest `__version__` from GitHub (`raw.githubusercontent.com`, refreshed every 10 minutes) and compares with whichever is newer. The update banner, Settings → Update row and Update panel (new "latest on GitHub" line) all use it. If GitHub can't be reached, nothing changes. The PC's own page only gains this check once the PC is updated to this version.
- **The Meteor page fills the width** like the other pages. It was capped at 1280 px.
- **Meteor's Refresh and Restart buttons are no longer squeezed.** They shared one narrow column of the status strip; that cell now spans two columns and the labels never wrap.

## v0.39.0 — 2026-12-10

### Added
- **Print → Placement in the cylinder: Meteor's Image X worked out from the machine's geometry instead of retyped for every print.**
  - **Image X** (`ImagePositions`) is how far Meteor travels after the product-detect sensor fires before the page starts. VPI computes it as the PD-to-cylinder-edge distance (measured once) plus where this job's part sits in the cylinder. It is scaled by the encoder calibration, so the real travel is right even when an encoder pixel isn't exactly 25.4/720 mm.
  - **Part position.** Each job's part position is saved per job and defaults to centred. A diagram shows the part in the round bore, and a part that pokes outside it is flagged.
  - **Automatic placement.** With "set Meteor's Image X at print start" on, print start sets Image X through the Remote API and reads it back. The start is refused (before any run opens) if Meteor won't take it (for example, its Setup window is open), reports another value, or the part doesn't fit. Works whether VPI drives Meteor or it prints from the hot folder. "Set Meteor's Image X now…" does the same by hand, after an in-page confirmation. Every change is logged, and the run records what was set.
  - **Calibrate the PD-to-edge distance** (once) in one of four ways:
    - from a print you have: the Image X it used and how far into the cylinder its image landed;
    - corrected after a test print: where it was meant to start and where it did;
    - by jogging the nozzle line over the cylinder's leading edge, using the PD sensor's measured position;
    - by typing the number in.
- **Runs → Encoder vs gantry: where the product-detect sensor fires.**
  - **How it's measured.** Each detect Meteor counts is located between the encoder positions read before and after it. The overlap of all the detects in a run gives the trigger position and its uncertainty: about ± 0.04 mm from 30 detects in simulation. If the detects don't all overlap, the report says so (the sensor may have moved).
  - **Using it.** "Use as the PD position" saves the result for the jog method.

## v0.38.3 — 2026-12-10

### Fixed
- **E-STOP is always on screen.** The top bar is one row, and with 9 tabs it needs about 1650 px, so on narrower windows the E-STOP button ran off the right edge (at 1280 px it sat entirely off-screen and had shrunk to 54 px). E-STOP and the icon buttons now never shrink. Below 1700 px the bar tightens its spacing and drops the "MachineMotion 2" and "Build" labels. Below 1400 px it hides the wordmark. The connection pill then shortens its label (full text on hover), and the tabs scroll sideways only as a last resort. Checked from 800 to 1920 px: E-STOP is fully visible and 130 px wide at every width.

## v0.38.2 — 2026-12-10

### Added
- **Hand-off from RFAM Suite.** Opening the console with `?open=<job folder>` (or a file inside it, such as `job_info.json`) selects that job once the operator answers and shows the Job view, as if it had been picked from the list. The usual rules apply: the folder must be under a configured jobs root, and a running print refuses the change.

## v0.38.1 — 2026-12-09

### Fixed
- **Update and folder banners no longer cover the tabs.** They floated (`position: fixed`) over the page, placed for a 40 px top bar when it is 56 px, so they covered the top bar and the Meteor tab bar. They are now a full-width row above the console that pushes the page down, and dismissing one gives the space back. Every page still fits the window (checked at 1024×768).

## v0.38.0 — 2026-12-09

### Changed
- **Meteor is 5 tabs grouped by job, with the same layout on every tab.** Live (was Printhead live + Live swaths), Operate, Health, Nozzles (was Nozzle coverage + Voltages & nozzles) and Setup (was Waveforms & setup, plus the encoder calibration sweep, which moved from Live swaths). Every tab is: the Meteor status strip, then four key figures, then a main column (what you watch or do) and a side column (settings, rules, history), which stack into one column beside the dock.
- **Four key figures per tab, from real readings** (`lib/meteor_figures.ts`): Live — layer, swaths, fire frequency, encoder fit; Operate — at spittoon, last spit, queue, muted; Health — head temperature, heads, power watchdog, errors today; Nozzles — missing nozzles, head voltage, nozzles used and missing nozzles under the part (once a job is analysed); Setup — waveforms, live voltage updates, encoder calibration, spit/tickle frequency. Unknown values show "—" with the reason, never a healthy-looking number.
- Nothing was removed: the same 71 controls before and after (counted on the live page). "Swath details" is now a fold inside "Swaths this layer". Live reads each Meteor source once (the two old tabs polled swaths separately).

## v0.37.3 — 2026-12-09

### Fixed
- **Two-stroke jobs show and check every layer correctly.** A job whose `job_info.json` has `pages_per_layer` m carries one page per jet stroke: layer k owns pages (k-1)*m+1 .. k*m. The Job tab used page k as layer k, so every second layer looked like its second stroke and the upper half of the job never showed. Layer k now shows stroke 1 of layer k, the job card says "2 pages/layer", and a job counts as complete only when every stroke page is present.
- **Meteor control refuses two-stroke jobs instead of printing them wrong.** It queues one page per layer, so a `pages_per_layer` 2 job would have printed its strokes as separate layers. It now reports not ready with the reason; print such jobs in MetPrint hot-folder mode with that many jet passes.

## v0.37.2 — 2026-12-09

### Fixed
- **Meteor page scrolls and stays in its column.** The page had no scroll area and no `min-width: 0`, so everything below the window was cut off and the no-wrap tab bar stretched the page under the right-hand dock (hiding "Voltages & nozzles" and "Waveforms & setup"). It now scrolls like the other pages, fits its column, and the tabs wrap.
- **Meteor tabs no longer reload when you switch back.** Each switch used to unmount the tab, so it flashed "Reading…" and lost its state (e.g. the Nozzle coverage folder). Opened tabs now stay mounted but hidden, and pause their polling of the lab PC while hidden (0 requests from hidden tabs, measured). Switching tabs starts the new tab at the top.

## v0.37.1 — 2026-12-09

### Fixed
- **"Console vs operator" means this computer again on a relay.** Through `vpi-serve --relay`, `/api/health` is forwarded to the lab PC, so the status-bar badge, its popover, Settings → Update and the update banner compared the console against the lab PC (a Mac that had updated still showed `op v0.34.0 ≠`). They now compare against the operator on this computer: the relay reports its own version, commit and OS at `/relay/status`. The lab PC shows only as an indicator: a banner line "The lab PC (server) is on vX and needs updating", a "lab PC" row in Settings → Update (whose Windows command is the one to run on the PC), and "· lab PC X needs updating" on the Settings row.
- **The macOS full-install command keeps relay mode.** On a relay computer it passes `VPI_RELAY_LINK="<link file>"` to the installer, which regenerates the background service; without it the service came back as a plain local operator that no longer reached the lab PC.

## v0.37.0 — 2026-12-09

### Added
- **Meteor → Live swaths → Calibrate encoder vs gantry: a calibration sweep.**
  - **What moves.** The printhead gantry (axis 3) only: full passes at the print speed and at half of it, then stops at the same places in both directions. You can set the span, speeds, passes and stops; the defaults run printhead home + 20 mm to end − 20 mm in about 2½ minutes.
  - **Before it starts** (`POST /api/encoder/sweep`): armed, both gantries referenced, the recoater docked at home (0 mm to the print routine's recoater home + 2 mm) and not moving, Meteor's encoder being read, and nothing else running. The card lists anything missing and asks for confirmation in the page.
  - **During the sweep.** The recoater is checked again before every move, and the sweep stops if it has left home.
  - **Afterwards.** The printhead speed and acceleration go back to the print plan's values. The raw data and the report are saved under `.calibrations/encoder_sweeps/<time>/`, and "Use this sweep as the calibration…" saves the result.
  - **Cancel and STOP.** Cancel takes effect after the current move; STOP and E-STOP still stop the gantry at once.

### Changed
- **Telemetry now records when the positions were read** (`pos_timestamp_ns`, a new last column in `telemetry.csv`). `host_timestamp_ns` is taken at the end of the poll, whose length depends on how many axes are moving. The encoder fit uses the new time, which removed a speed-dependent bias in the scale and backlash.
- **The encoder report gives an uncertainty for scale and backlash.**
  - **Scale:** ± one standard error, widened for correlated samples.
  - **Backlash:** measured from stops at the same position in both directions (the sweep's stepped passes), so error along the axis can't pass for backlash. It shows "none measurable" unless it is beyond both two standard errors and the gantry's 0.1 mm readout.

## v0.36.0 — 2026-12-09

### Added
- **Meteor's encoder next to the printhead gantry, live and per run.** Reads only; nothing is written to Meteor or MachineMotion.
  - **Sampling.** VPI reads Meteor's encoder (`FireFrequencyReq`: position in print pixels, fire frequency, product detects) at 50 Hz, and only while the operator is already connected to Meteor. Beside it, VPI keeps MachineMotion's printhead-axis samples. Each recorded run gets `meteor/encoder.csv`: every change, plus a heartbeat once a second while the value is held.
  - **Meteor → Live swaths → Encoder vs gantry.** Encoder and gantry position, speed, acceleration, the fire frequency as a speed, how often Meteor really refreshes its count, and the **drift** between the two over the last minute of motion. Two 20-second charts show encoder vs gantry speed and gantry minus encoder.
  - **Runs → Encoder vs gantry (`GET /api/analysis/{run}/encoder`).** VPI fits `gantry = a·encoder + offset` at the best time lag, with a separate backlash term.
    - **Scale and time lag.** Scale error in ppm, how much that is over the distance travelled, and the time lag.
    - **Backlash.** Measured from the stops at the end of passes, because at a steady speed backlash and lag look the same. It is accurate to the gantry's 0.1 mm readout.
    - **What's left over.** The rms and p95 of the remaining disagreement, and a chart of it every 10 mm along the axis, per direction (belt or rack error).
    - **Speed and acceleration.** Charts of speed (encoder vs gantry) and encoder acceleration, plus a table per pass: cruise speed by each, speed error, peak acceleration and deceleration, rms.
    - **Fire frequency check.** Meteor's fire frequency should match its own encoder count.
    - **Resets and stale reads.** A re-zero of the encoder between jobs is detected and fitted with its own offset. Reads of a cached count that hasn't refreshed yet are not interpolated as a staircase.
  - **Calibration (`/api/encoder/calibration`).** "Use this run as the calibration" saves the measured scale and lag as VPI's own record, with a history file, after an in-page confirmation. It is refused when there was too little travel (under 50 mm), no motion, or a scale more than 2 % off. The live view then shows the encoder in gantry millimetres. When the scale is off, the report also says what it would mean either way: the Meteor `[Encoder] Multiplier/Divider` that would correct it if the gantry is right, or how far MachineMotion's distances read if the encoder is right.

## v0.35.2 — 2026-12-09

### Fixed
- **The update banner names the right machine through a relay.** A `vpi-serve --relay` operator forwards `/api/health` to the lab PC, so the banner showed the lab PC's Windows command as if it were for the relay computer (a Mac). The relay now reports its own version and OS at `/relay/status` (readable by the hosted console), and the banner says "The lab PC is running vX — run this on the lab PC", adding the relay computer's own command only when the relay itself is out of date. The dev server proxies `/relay` too (`VPI_DEV_OPERATOR=host:port` points it at another operator).

## v0.35.1 — 2026-12-09

### Changed
- **Print is back to its previous layout.** The 0.35.0 Print redesign (header facts, readiness chips, side column) is reverted while a better version is worked out. Every control is where it was before 0.35.0.

## v0.35.0 — 2026-12-09

### Changed
- **Print is rebuilt to put live readiness first.** One header shows the job (or manual print), layers, build height, estimated time, heater and **powder in the feed vs. needed** (plus printhead layers ready with a job), with Choose a job, Save changes and Start beside them. It replaces the status strip and the separate "Configure & start" heading. Readiness is one strip of chips: a tick when fine, and the reason plus the fix button inline when not (printer, settings, bed primed, powder, printhead firing). The three step boxes and the scattered warning lines are gone. The side column has the **Build stack** visualizer (precoat / print / postcoat), where the bed was primed and the pistons right now, the run options, the nozzle card and Job vs. print. The everyday settings and both advanced folds are unchanged; nothing was removed (the same 120 controls as before). While a print runs or after it ends, the page is unchanged apart from sentence-case labels.

## v0.34.0 — 2026-12-09

### Added
- **Analysis → Nozzle check: which nozzles didn't fire.**
  1. **Make a ladder test job** (`POST /api/nozzle-check/job`, written into the hot folder). Every nozzle in a span prints its own 2 mm dash. Nozzles are split into 16 interleaved steps along the scan, so neighbours in a step are 0.56 mm apart. There is a full bar at the start, and a partial end bar so the pattern has no mirror twin. The page is a 4-bpp WhiteIsZero TIFF with the eLab Pro / `meteor_rip` tag layout, so VPI and MetPrint treat it like a slice job.
  2. **Print it as one layer**, with the pre-jet photo on.
  3. **Check that run** (`GET /api/analysis/{run}/nozzle-check`). The ladder is placed on its bars (8 orientations plus a ±3 px fit), and each nozzle's dash is looked for in its step. The check reports the missing nozzles, unreadable steps and the dash spacing, or `too_coarse` (with the step count to use) when the camera can't separate neighbouring dashes.
  4. **Add them to Meteor's missing-nozzle list**, merged with what's there and never replacing it, after an in-page confirmation.

## v0.33.0 — 2026-12-09

### Added
- **Meteor → Operate → Outputs: the controller's four spare outputs** (PCC GPIO, `SIG_OUT1..4`). Each output has a name (what's wired to it) and a rule: **manual** (the default; VPI never touches it otherwise), **on while a print runs**, or **on during a timed clean**. A background loop brings rule outputs to their rule's state, sending only changes and recording failures. A graceful operator stop switches rule outputs off and leaves manual ones alone. Meteor doesn't report output state, so the card shows what VPI last set. Switching by hand mid-print asks for confirmation.

## v0.32.0 — 2026-12-09

### Added
- **Meteor → Nozzle coverage.** For any sliced job, which of the head's nozzles each layer uses, with Meteor's missing nozzles (or a what-if list) marked where they would hit the part, layer by layer. It shows a head bar (how many layers use each nozzle) and a layers × nozzles usage map.
  - **Mapping:** image rows map one-to-one onto nozzles at 720 dpi, Meteor's image Y offset is applied, and the Xaar 2001+/2002 has 2000 nozzles. The first Meteor-driven print's saved swath list confirms this.
  - **Ink levels:** every ink level counts (grey-level pages).
  - **Checked on real jobs:** the 184-layer graded pyramid uses nozzles 84–742 (33% of the head) and takes 0.4 s; a what-if dead nozzle 300 hits it on layers 1–121.
- **Meteor → Printhead live.** What the head is printing now, next to how it is:
  - **Printing:** print state, layer and slice, and the current step.
  - **Nozzles:** the band this slice uses (against the whole job, with missing nozzles under the part flagged).
  - **Swaths:** Meteor swath progress.
  - **Health:** the Meteor link, the hottest head against the limit, PrintEngine errors in the last 10 min, mute, watchdog renewals and fire frequency.
- The print status now reports `print_layer`, the slice page being printed.

## v0.31.0 — 2026-12-09

### Added
- **Analysis → Diff map: what changed on the bed.** Shows the amplified difference between two bed photos (`128 + gain × (after − before)`: grey = unchanged, darker or lighter = the later photo is darker or lighter). It compares two stages of one layer (e.g. after heating minus after jetting) or the same stage against the previous layer. A strip scores every layer (the share of the image that moved ≥ 8 grey levels) so outliers stand out; click a bar or step prev/next. It needs no bed calibration, so it works on every recorded run: on `E:\vpi-runs` it scores a 49-layer run in about 7 s and picks out pyramid layer 29 (50% changed after heating, against about 13% typical).

## v0.30.0 — 2026-12-09

### Added
- **Analysis → Print check: where binder landed, compared with the slice.** For each printing layer, the bed photos before and after jetting (`pre_jet` − `post_jet`; the after photo alone as a fallback) give the jetted area. The slice is aligned over it in all 8 right-angle orientations, since nothing records the image's placement on the bed. It then reports coverage of the part, overspray, coverage per Meteor swath, and streaks along the scan (rows that printed far less than their neighbours: dead or deflected nozzle groups). There's a per-layer overlay and a whole-run summary. It needs a bed calibration, and works best with the `pre_jet` photo turned on.
  - When the photos show no binder at all, it reports **"no binder visible"** instead of failing the layer. That is the case on every recorded run so far (`E:\vpi-runs`, 2026-09): the binder doesn't show to the camera there, so a bench check is needed before this can judge real prints.
- **Meteor's swath list is saved with each run.** During a Meteor-driven print, the operator saves the swath list after each confirmed layer (`<run>/meteor/swaths_cad_NNNN.json`); it never faults the print.

## v0.29.1 — 2026-12-09

### Fixed
- **The Mac service installer sometimes left nothing running.** Reinstalling (e.g. to switch to relay mode) unloaded the old launchd job and loaded the new one straight away; launchd had not finished the unload, refused with "5: Input/output error", and the script still printed "Installed + started". It now waits for the old job to be gone, retries, exits with an error and the manual commands if launchd still refuses, and reports what actually answers on the port (`/relay/status` in relay mode, `/api/health` otherwise).

## v0.29.0 — 2026-12-09

### Changed
- **Settings is now grouped lists (like macOS System Settings).** The same 14 sections, grouped as Calibration (in first-time order: board → capture pose → calibrate → validate → history → manual), Cameras, Machine, and Data and access. Every row shows its live status, e.g. the active calibration's date, the last validation's worst error against the 0.05 mm target, the piston maxes, remote access on/off, whether a run drive is connected, and whether the operator matches the console. A line at the top says what needs attention. Opening a row shows that section's panel unchanged, with a grouped list beside it and "‹ All settings" to go back. Statuses only come from data the console already reads; if a read fails the row shows its plain description, never a guess.

## v0.28.0 — 2026-12-09

### Added
- **Meteor → Operate → Mute.** Blank head 1's rows 1–2, rows 3–4 or the whole head, even mid-print (Meteor's force-white signal; on the HDC-2H2001 the signal's row bits select row pairs). A muted part prints blank until unmuted. Meteor doesn't report this state, so the console shows what VPI set, with a banner across the Meteor page while anything prints blank. Mid-print changes ask for confirmation.
- **E-STOP also stops the heads (opt-in, off by default).** When on, E-STOP also blanks every driver board, aborts the Meteor job and powers the heads off. Each step runs even if another fails, and all of it runs on its own thread, started before the gantry stop, so the gantry is never delayed. The last E-STOP's steps and any errors are shown under Operate → Mute.

## v0.27.0 — 2026-12-09

### Added
- **Use the lab PC from another computer without the Cloudflare page (`vpi-serve --relay`).** The operator on another computer (e.g. the Mac) can run as a relay to the lab PC's remote access. It reads the lab's current address from `VPI remote link.html` in the shared Dropbox folder, logs in with the passcode saved on that computer (`vpi-serve --save-passcode`, stored readable only by you), and forwards every request and websocket. The usual console (`localhost:8020` or the GitHub Pages one) then drives the lab PC directly, with no Cloudflare page or login. When the lab restarts with a new address, or its session ends, the relay picks up the new link and logs in again by itself. For the Mac background service, set `VPI_RELAY_LINK` when running `deploy/install-operator-service.sh`.

## v0.26.0 — 2026-12-09

### Added
- **Meteor → Head health.** Head temperatures (read every 5 s, one-minute bars over the last hour), each head found on the controller and its serial number where the head reports one (the Xaar 200X does not), and every PrintEngine error since the operator started with what VPI did about it. Routine messages from harmless reads are left out.
  - **Rules** (off by default, saved in `.meteor_health.json`): pause the print on a PrintEngine error, and/or when a head goes above a temperature limit. They pause the VPI print, so motion stops at the next safe point too, and only while a print is running. A head that stays hot is reported once; it re-arms after cooling.
  - **Head-power watchdog** (off by default): while armed, the operator renews a 1–65 s timer on the controller; if the operator crashes, the PC sleeps or the network drops, Meteor powers the heads off by itself. Stopping the operator normally disarms it, so restarts and updates don't cut head power.
- **Meteor → Live swaths.** The current Meteor job's swaths, as a top view and a table (direction, Y, start and length in pixels, printed / printing / waiting), the encoder's fire frequency, product-detect count and scan position, and Meteor's job events. Read once a second while the tab is open; it changes nothing.
- **Jobs grouped by project (Job tab).** A job whose `job_info.json` carries a `label` (project, name, status, run order, when to run; written by the lab's labeling tool) is listed under its project, in run order, with its label name, a status chip and its "when to run" line. The project with a job to run next comes first; projects whose jobs are all obsolete start collapsed; unlabeled jobs sit under "Unlabeled". The console only reads labels (it never writes to the hot folder), and a missing or malformed label never stops a job loading or printing.

### Changed
- The Meteor tab only reads Meteor's calibration on the Voltages and Waveforms tabs (each read makes MetIndustrial log routine errors).

### Fixed
- **Runs no longer lists the calibration folders.** `vision_calibrations/` and `validations/` live in the experiments folder but are not runs; they showed up as two Runs cards whose files all failed to load (HTTP 400).

## v0.25.1 — 2026-12-09

### Added
- **Remote access from anywhere (Settings › Remote access).** The lab PC's operator can open a Cloudflare quick tunnel (`cloudflared`, no admin rights, no VPN, no inbound firewall rule) and gets a public `https://….trycloudflare.com` address for the full console. Everything that arrives through the tunnel needs a passcode first (scrypt-hashed; sessions are signed cookies that last 30 days and end when the passcode changes; 5 wrong tries lock that address for a minute). Use on the lab PC itself is unchanged. Turning the tunnel on or off and changing the passcode only work on the lab PC. The address changes each time the tunnel starts, so the operator writes `VPI remote link.html` (which opens the current address) to the experiments folder for opening from Dropbox elsewhere. "Start with the operator" brings it up at every boot.

### Fixed
- **Cameras that never connect now say why.** On the lab PC the cameras had dropped off USB (both at once on 8 Dec 10:26) and their ports failed with Windows error code 43 ("device descriptor request failed"), so the browser had no camera to open and "Grant camera access" could not help. When the browser sees no camera, the camera prompt now asks the operator (`GET /api/vision/usb-health`, Windows only, no admin needed) whether Windows sees the USB Video cameras, when they were last seen and which USB devices failed with code 43, and shows one instruction: power-cycle the camera hub and replug, ideally into a powered USB 3 port.

## v0.25.0 — 2026-12-08

### Added
- **Drive the lab PC's Meteor from another computer (e.g. a Mac).** Start the operator with `--meteor-host <lab PC>`; MetIndustrial accepts several clients and sends its events to all of them, so it runs alongside the lab PC's own operator (checked on the lab PC on 2026-12-08).
  - **`--meteor-path-map SRC=DST`** (or `$VPI_METEOR_PATH_MAP`): MetPrint opens job files itself, so a print queued from another machine needs its paths translated, e.g. `"/Users/me/GaTech Dropbox=C:\Users\me\GaTech Dropbox"`. Without it, queuing a print on a remote Meteor stops with that instruction instead of sending a path MetPrint can't open.
  - **The Meteor config stays on the Meteor PC.** A remote operator no longer reads its own machine's Meteor cfg; the Waveforms & setup tab says to edit it from the lab PC.
  - **Spit frequency with no known base:** a spit or clean at a frequency leaves it set and makes it the base (an operator on another PC can't read the cfg's tickle frequency to restore).
  - The Meteor tab shows which host it is driving.
  - The macOS/Linux installers pass `VPI_METEOR_PATH_MAP` to the background service.
- **`vpi-serve`, `vpi-probe` and `vpi-monitor` run from any folder.** `install.sh` and `install.ps1` now install them with `uv tool install --editable`, so they run the checkout's code and pulling updates them. Before, they only worked as `uv run …` from inside `backend/`.
- **Settings → Update & install.** Shows whether the operator matches the console and, at any time, the update command the out-of-date banner shows, the full install/repair one-liner, and the commands-only install, for macOS, Windows or Linux (the operator's OS first).
- **The update command also refreshes the `vpi-*` commands,** and on Windows restarts through `deploy\restart-operator-service.ps1` instead of Stop/Start-ScheduledTask, which could leave an old operator holding the port.
- **Installers pass a Meteor host to the background service.** On Windows, `-MeteorHost` defaults to `localhost` when Meteor is installed on the PC (`-MeteorHost none` turns it off). On macOS and Linux, set `VPI_METEOR_HOST`. Re-running an installer no longer drops `--meteor-host`.

### Fixed
- **`.\install.ps1` failed to parse under Windows PowerShell 5.1 when run from a checkout.** Em-dashes in its strings were misread without a BOM; they are now plain hyphens. The `irm … | iex` install was not affected.

## v0.24.0 — 2026-12-08

### Added
- **Meteor control over the Meteor Remote API.** The operator now talks to MetIndustrial/MetPrint directly (JSON over TCP, ports 5555/5556) instead of only staging files in the hot folder. Enable it with `vpi-serve --meteor-host localhost` (or `$VPI_METEOR_HOST`).
  - **New Meteor tab.** *Operate*: spit (count, head, frequency), timed clean (time × frequency, cancellable), head power, idle tickle, spit/tickle frequency, Meteor job queue and a test trigger. *Voltages & nozzles*: live head-voltage trims and missing-nozzle compensation. *Waveforms & setup*: waveform and drive voltage per head and waveform slots, written to the Meteor cfg with a backup and loaded by a MetIndustrial restart from the page.
  - **Every spit is position-interlocked.** It fires only with the printhead stopped within 2 mm of the spittoon (the plan's purge position). With no controller connected, the operator can confirm the position by eye. That is refused during a print, ignored whenever a real position exists, and logged with each spit.
  - **Opt-in Meteor control of a print (`meteor_control`).** The print queues its job on Meteor at setup, spits on the purge schedule, triggers each layer's page (external product detect or a software one), and checks the page reported Printed before the next recoat. A missed page faults the print instead of shifting every later layer. Off by default: plans compile exactly as before.
  - **Spit during a print:** the Print tab has a spit card; mid-print it queues the spit for the next time the head stops over the spittoon.
  - **Verified on the lab PC on 2026-12-08:** spits and a 5 s clean (45,000 fires per nozzle) on the Xaar 2002 through MetIndustrial, with no PrintEngine errors.
- **Python client (`vention_printer_interface.meteor_remote`)** with a CLI: `python -m vention_printer_interface.meteor_remote status | spit | listen | …`. Stdlib only.

### Fixed
- **The print-settings TypeScript mirror ignored `purge_position_mm`.** The UI preview always held the purge at the printhead start position.

### Notes
- **Every Meteor calibration read on this head makes MetIndustrial log three harmless `Invalid row in GetVDefault` errors.** They are tagged as routine and never fault a print. MetIndustrial also re-reports its own error log lines as new errors; the client drops those copies.

## v0.23.1 — 2026-11-13

### Fixed
- **Windows: after an update the operator would not restart.** An operator started on 2026-10-23 had outlived its scheduled-task run. It kept port 8020 and kept serving the old code, and every new task run exited at once (last result 3) because the port was taken.
  - **New `deploy\restart-operator-service.ps1`:** stops every operator process for the port (whole process trees), starts the task, waits for `/api/health`, and warns if the version it reports is not this checkout's.
  - **Refuses while busy:** it will not restart during a print, park macro, homing, recording or with the heater on, because restarting drops the printer connection. `-Force` overrides.
  - **`install-operator-service.ps1` uses it,** so the installer gets the same clean stop and the same refusal while busy.
- **Windows: the operator could open the wrong camera, or a scanner, for a role.** Found on the lab PC on 2026-11-13, after the cameras were replugged.
  - **A scanner was listed as a camera.** "EPSON Perfection V39II" is an Image-class device, but its name has none of the words the filter looked for, so it was listed. That pushed every later camera one index along, and the fallback for unassigned roles made the scanner the science camera. An Image-class device now counts only when it runs the UVC camera driver (`usbvideo`).
  - **Camera numbers did not match what OpenCV opens.** Each camera's index came from the Windows device list, assumed to match DirectShow's order, and on the lab PC the two ELPs came back in opposite orders. A role saved by camera id would then open the other camera. The index is now each camera's position in DirectShow's own list, read without opening any camera. If DirectShow can't be read, it falls back to the old order.
  - **Tests now use the lab PC's real device list,** captured on 2026-11-13, in place of a made-up one.

## v0.23.0 — 2026-10-27

### Added
- **Calibrate on the certified chessboard.** Settings → Calibrate → Auto has a new board choice: the certified plate (DEvision Q18-100-4.5, 17 × 17 corners, 4.5 mm).
  - **Why:** on 2026-10-27 the ChArUco calibration validated at a worst corner of 0.075 mm. Every miss was at the left and right edges, which the 4×4 ChArUco never covers, and the engraved board is about 0.2 % small. The plate is flat, manufactured, and fills the photo.
  - **Numbering the corners:** a plain chessboard has no markers. The photos near the capture pose show the whole plate and number every corner. Further along the sweep the plate runs off the photo, and the encoder works out which corners those are. A photo that cannot be numbered safely is dropped and listed, never guessed.
  - **Length reference:** the plate's millimetres are used as they are. The recoater encoder becomes the independent check, shown as "length reference" in the run report.
  - **Self-check:** moving or rotating the plate works the same way as with the ChArUco.

## v0.22.1 — 2026-10-27

### Fixed
- **A validation could report a huge error from a bad corner detection.** The chessboard detector is not deterministic: on a good certified-plate photo it sometimes returned a grid that skips rows or columns, and that grid was scored (a 24 mm "failure" on 2026-10-27). A grid whose corner spacing is uneven is now retried, up to 4 times, and never scored.
- **Settings → Calibrations listed the newest validation twice.** Every validation also rewrites the old summary file, which was then shown again as a "numbers only" validation.

## v0.22.0 — 2026-10-26

### Added
- **Settings → Calibrations: every science-camera calibration, viewable long after it was made.** Each saved calibration is kept in `experiments/vision_calibrations/<version>/` with:
  - its calibration file;
  - the run report (every check, plus the point-method table);
  - the photos the Calibrate page showed: the capture-pose photo, the predicted grid, corrected onto the bed, and the lens-fit residual arrows.
- **On the page:** a newest-first list with photo size, lens fit and validation status. Selecting one shows its numbers, photos (click for full size), self-check, run report and every validation against the certified plate, with photos.
  - An unvalidated calibration reads **not validated**, never as passing.
  - A validation from before photos were kept is labelled "numbers only".
- **Use this calibration:** makes an older calibration the one in use again, after a confirm dialog that warns when its photo size differs from the calibration in use. The operator refuses a size mismatch when the photo size is stated.
- **Validations keep the photo as taken (`raw.jpg`)** next to the annotated one, so a clean picture of the certified plate is always available. The Validate panel links to it.
- **Older and manual calibrations:**
  - Manual calibrations (homography form, manual capture wizard) are kept too, as numbers only.
  - On start, the operator archives the calibration in use if the history doesn't hold it yet. It adds that run's report and photos only when the stored sweep is provably the run it came from (identical solve numbers, solved before the save).
  - Real data: `cal-20261026T192538Z` was archived with its report and all four photos from the stored sweep.

## v0.21.0 — 2026-10-26

### Added
- **Each calibration run picks its points by held-out accuracy.** The solve now fits three ways and keeps the one that best predicts photos it was not fitted on:
  - every identified point (chessboard and marker corners);
  - the same, minus points the lens fit misses by more than 3 px;
  - chessboard corners only.
  - **How it is scored:** each photo is left out in turn, the calibration is refitted on the others, and the left-out photo's points are predicted. Every method is scored on the same points (all points of the left-out photo), so a method with fewer, cleaner points gets no easier test.
  - **Rule:** the lowest average error among methods that pass the run's limits wins. A method must beat an earlier one by at least 1 µm to replace it; `all` is first.
  - **On the real 2026-10-26 sweep:** all points 32.8 µm average / 98 µm worst; outliers dropped 32.8 / 100 µm; chessboard only 84.8 / 716 µm. Chessboard-only extrapolates poorly to the frame edges from 76 points. Scored on its own points it read 28.4 µm, which is why the scoring set is fixed. All points are kept.
  - **Where to see it:** the run report shows all three with the kept one marked. The saved calibration records `point_method` and the table in its provenance.
- **Frame board preset (10 × 7, 12 mm squares).** Sized to fill the zoomed science-camera view in one placement on the substrate.

### Fixed
- The held-out accuracy check no longer crashes on a photo with fewer than 4 points of the kind being fitted. The real sweep's edge photos have 0–3 chessboard corners.

## v0.20.0 — 2026-10-26

### Added
- **Calibrate with several board placements in one run.** The recoater only moves the board along one axis of the photo, so one placement calibrates a band. At the 2026-10-26 zoom the board covered ~47% of the photo width, and the lens correction over the rest was extrapolated by up to ~5 mm.
  - **How:** after a sweep, press **add a board placement**, move the board to a part of the bed not yet covered (left or right, flat on the same surface), and sweep again. Repeat as needed; the solve combines every placement.
  - **What the solve does:**
    - The lens fit uses every photo of every placement.
    - The bed frame stays on the first placement's capture-pose photo.
    - Each later placement gets its own encoder-shift check, since its board pose differs; the encoder scale is pooled.
    - With two or more placements, the lens's optical centre is also fitted, because it is measurable once the data spans the frame.
  - **Effect on a synthetic lens like the real one** (board over 41% of the frame): the error where only the second placement reached drops from 29 µm with one placement to 13 µm with two.
  - **Where to see it:** the run report lists placements and photos per placement, and the per-photo table shows each photo's placement.

## v0.19.3 — 2026-10-26

### Fixed
- **The calibration inherited the engraved board's scale error, so certified validation failed.** Two independent references showed the calibration's millimetres too large: the recoater encoder said 0.20% (scale ratio 1.0020), and the certified chessboard said 0.27% (scale bias 1.0027). The ChArUco board is engraved about 0.2% small. The self-check could not see it, because it measures the board with its own ruler.
  - **Encoder mm:** the solve now rescales the calibration to the recoater encoder's millimetres.
  - **Shift check:** it is measured with that scale fitted out.
  - **Self-check:** it compares against the board's measured true size.
  - **Limit:** a disagreement of more than 0.5% fails ("measure the board's scale bar with calipers") instead of being absorbed.
  - **Effect on the real 2026-10-26 sweep:** the error on unseen photos dropped from 0.066 to 0.033 mm, the worst point from 0.140 to 0.098 mm, and the encoder-shift check from 0.061 to 0.033 mm.
  - **Recalibrate** to get the corrected scale.
- **Validation now shows why it passed or failed, on the actual chessboard photo.** Every corner is coloured against the target (green / amber / red), with an arrow towards where the calibration says it should be. Corners outside the calibrated area are grey, and the area is outlined. The result also gives the error with scale removed and says whether the miss is mostly scale. Every validation photo and result is stored under its calibration version (`experiments/validations/<version>/`).
- **Validate said "No calibration loaded yet" right after saving one.** Status now reports the saved calibration when the camera service is idle; print stills already used it.

## v0.19.1 — 2026-10-21

### Fixed
- **http://localhost:8020 showed a months-old console.** The operator serves its own copy of the console from `frontend/dist`. That folder is not part of git, so `git pull` + `uv sync` never rebuilt it: the lab Mac served console 0.10.4 (built 2026-09-21) next to a 0.19.0 operator.
  - Each console build now writes `dist/version.json`. The operator serves its copy only when that version matches its own.
  - Otherwise `http://localhost:8020` explains why (both versions) and opens the current console on GitHub Pages.
  - A build without a version stamp counts as out of date.
  - The API is unaffected.

## v0.19.0 — 2026-10-21

### Added
- **Lens-fit residual arrows.**
  - Each board point's residual (direction and size, enlarged) is drawn in the run report's photo map and on the capture-pose photo.
  - Arrows lined up in one direction show a systematic misfit; scattered ones show noise.
  - On a rendered board they already show marker corners biased outward (sub-pixel refinement is built for chessboard X-corners, not a marker's L-corner).
- **Fine board preset for 20 MP stills:** "fine — 12×12, 5 mm" (3.75 mm markers, DICT_4X4_100).
  - 121 chessboard corners instead of the 4×4 board's 9, in a 60 mm pattern that fits the 98.5 mm round cut.
  - Chessboard corners are the accurate kind (OpenCV ChArUco tutorial).
- **The last sweep's photos are kept** on this computer, outside Dropbox (`~/.vpi-cache/autocal_last`, override with `VPI_AUTOCAL_PHOTO_DIR`).
  - Overwritten by the next run, about 500 MB at 20 MP.
  - Before this, no calibration photo was stored anywhere.
- **Compare detection methods on the stored photos** (Calibrate page, after a solve). Three ways of finding the points are each measured on photos the fit never saw:
  - as now;
  - marker corners not refined;
  - corners placed through the solved lens.
  - The last two follow the OpenCV ChArUco tutorial. Nothing changes by default until real photos show a win.

### Not changed
- **Single-pass registration of print stills was tried and dropped.** On a ground-truth test it was no sharper (6.341 vs 6.338 grey-level error). At 20 MP it saves 0.17 s per still but costs 1.9 s on the first still and ~56 MB of memory.

## v0.18.0 — 2026-10-21

### Added
- **Overlays on the active calibration image.**
  - **Live view** (Calibrate page, before the sweep and while placing the board for the self-check). The science camera with every identified point drawn on it is refreshed every 0.5 s:
    - green dots = chessboard corners, with their ids;
    - amber dots and outlines = ArUco marker corners;
    - green dashed outline = the area already covered by the sweep photos.
  - The preview is look-only (`POST /api/vision/autocal/preview`, no motion) and pauses while a full-resolution photo is taken.
  - **During the sweep:** each photo shows the same overlay plus the area covered so far.
  - **After the solve:** the capture-pose photo is shown twice:
    - *as photographed*, with the board's square edges drawn where the new calibration predicts them (they should lie exactly on the real edges);
    - *corrected onto the bed* (lens distortion removed), where those edges are straight.
  - Both show the calibrated-area outline (`GET /api/vision/autocal/overlay.png?view=raw|corrected`). The corrected view takes about 0.25 s at 5120×3840.

## v0.17.0 — 2026-10-21

### Added
- **Calibration run report on the Calibrate page.** Every solve shows:
  - each check with its value, its limit and pass/fail (lens fit in mm on the bed, encoder-shift, usable photos, scale, calibrated area);
  - where the lens error sits (chessboard vs marker corners, photo centre vs edge);
  - a map of every board point seen in the photo, with the 9 coverage regions;
  - the calibrated area drawn on the bed;
  - a table of each photo (recoater position, points, chessboard corners, markers).
  The report is saved by the operator, so it survives a reload or restart ("Last run report").
- **Compare with the calibration in use.** The report puts the new run side by side with the saved calibration (photo size, lens fit, encoder shift, scale, area, photos) with a plain verdict: better, worse, mixed, no calibration saved yet, or "the saved calibration does not apply to photos of this size".
- **Solve after a stop.** When a run stops early (a missed position, Stop pressed), its photos are kept. Once at least 5 have the board found, the page offers "solve the N photos taken" instead of starting again. The 23-photo run of 2026-10-21 would have passed this way.

## v0.16.2 — 2026-10-21

### Fixed
- **Automatic calibration stopped at random positions, often the very first ("never starts on the first run").** The console polls the operator every 50 ms, but the operator re-reads the recoater position from the MachineMotion only about every 290 ms. Once the MachineMotion answers "move complete", which it does for a moment from the *previous* move, the operator stops asking. The console counted one cached reading seen on three polls as "three stable readings". About 0.5 s into a move it decided the recoater had stopped, the position check refused the photo, and the run ended. In the real run the move to 403.3 mm was issued at 15:39:52.130 and "complete" was read at .312 and .559 only; the console gave up at about .6, while the recoater did reach 403.3 mm. Now only fresh telemetry samples count (a new operator timestamp). A still position more than 0.15 mm from the target is accepted only after holding for 2 s, so a move that starts late is not mistaken for a finished one, and an axis that really stops short is still reported. The camera-centring sweep uses the same wait.

## v0.16.1 — 2026-10-21

### Fixed
- **Automatic calibration failed at full resolution on a pixel limit that shrinks as photos grow.** The lens-fit limit was 0.5 px. That is 0.034 mm on the bed at 1920×1080 but only 0.013 mm at 5120×3840. The first full-resolution sweep (5120×3840, 24 photos, all 9 regions) failed it at 1.40 px, about 0.036 mm, while every millimetre check passed: encoder-shift 0.056 mm RMS, scale 1.0009, and a calibrated area of about 100 × 62 mm. The lens fit is now judged in millimetres on the bed (RMS px × mm/px at the image centre), with a limit of 0.05 mm matching the ±0.05 mm target. The result shows the mm figure and the pixels it came from, plus where the error sits: chessboard vs marker corners, and photo centre vs middle vs edge. Each solve saves its sweep points to `experiments/.autocal_last_sweep.json`, so a failed run can be diagnosed and re-solved without moving the machine again.
- **You can choose the calibration board on the Calibrate page itself.** The board used to come only from the Calibration board page, so a browser that had never opened that page (like the lab PC's) had no board. Opening that page also silently reset the board to its default, so the only working route was: Calibration board → re-select your board → Calibrate. Now the Calibrate page has a board picker. It lists the shipped presets plus any custom board you generated, starts on the last board used (the small 4×4 when there is none), and remembers your choice in this browser. The Calibration board page saves a board only when you change something there. A wrong square size still cannot pass unnoticed: the encoder scale check fails the run.

## v0.16.0 — 2026-10-21

### Added
- **ChArUco self-check before Save.** After a passing sweep, move or rotate the board anywhere in view and take a self-check photo. Every identified board point is mapped through the new (not yet saved) calibration, and the distances between points are compared with their true distances on the board. The result shows RMS, worst case, scale bias, and how many points were inside and outside the calibrated area. Save opens only when the self-check passes: RMS ≤ 0.1 mm, worst ≤ 0.2 mm, ≥ 12 points inside the area. A new photo or a new solve closes Save again. The result is stored with the calibration. If the board did not move since the sweep, the page says so. This is reused-board evidence and does not clear the "not validated" warning; only the certified chessboard does.

### Fixed
- **Validation failed whenever the certified chessboard ran off the photo.** That board (17×17 corners, 81 mm) is larger than the science camera's ~74 mm view, so the fixed-count detector never found it and every Validate photo was refused. Validation now uses the visible part of the board (any 5×5 corners or more). Known positions come from the corner grid × the caliper-measured pitch, and only corners inside the calibration's area are scored. The result says how many corners were scored and how many were outside. A chessboard entirely outside the area is refused with that reason, never passed on zero corners. An older calibration without a recorded area scores every corner and says the area is unknown.
- **Validate showed only "400 scale validation" when it failed.** The operator's reason (wrong photo size, chessboard not found, outside the calibrated area) is now shown.

## v0.15.0 — 2026-10-21

### Changed
- **Automatic calibration uses the whole ChArUco board.** Each sweep photo now contributes every identified point: the 9 chessboard corners **and** the four corners of every ArUco marker (32 more on the 4×4 board), each with its known board position. The first run calibrated only the middle third of the photo, because the chessboard corners span 32 of the pattern's 64 mm. With the marker corners the calibrated area grows to ≥ 55 mm across the recoater. On synthetic ground truth the mapping error is 0.009 mm RMS (chessboard corners alone: 0.011 mm), and it stays ≤ 0.03 mm when the marker corners are three times noisier. Each sweep photo reports its chessboard and marker counts.
- **Every science still is taken at the Camera-settings resolution**: print stills, calibration photos and validation photos alike. Each still opens the science camera alone and grabs its raw frame (lossless PNG), so the other live views pause for a moment. Before this release, the Mac (with lightweight mode off) took stills from a stream capped at 1080p. **Recalibrate after upgrading** if your science resolution is not 1920×1080. A calibration only applies to photos of its own size, and the Calibrate page warns when they differ.

## v0.14.1 — 2026-10-21

### Fixed
- **Automatic calibration photographed while the recoater was still moving.** The machine keeps reporting "move complete" from the previous move for a few polls after a new move starts, and the console's settle check accepted that: the first real run read positions 0.3–3 mm short of each target (463.6 mm for the 463.3 mm capture pose), so the solve found no capture-pose photo. The console now uses the operator's proven settle rule (the move must register, then three readings within one 0.1 mm count) and refuses a photo when the recoater stopped more than 0.15 mm from the target. The camera-centring sweep had the same bug and is fixed too.

## v0.14.0 — 2026-10-20

### Added
- **One-button science-camera calibration** (Settings → Calibrate). Place the ChArUco board (on the substrate or in the cylinder), press Start, confirm the planned recoater positions, and watch. The science camera rides the recoater, so the console sweeps it across the board inside a safety window you set (default 0–523 mm, remembered), approaching every position from the same side, and takes each still the same way print stills are taken. The operator fits lens distortion and the print-plane mapping at the capture pose (bed +X = increasing recoater mm, origin at the board's first corner) and checks scale against the recoater encoder. Pass needs ≥ 5 usable photos, lens fit ≤ 0.5 px RMS and encoder-shift ≤ 0.1 mm RMS; only a passing run can be saved. The calibration records the board placement and thickness (the board's top face is assumed to be the print plane for now) and only covers the area where corners were seen.

### Fixed
- **The manual calibration could never finish with a board that fills the frame.** Coverage now counts where board corners land, not the board's centre; the manual gate (under Advanced) is ≥ 6 views, ≥ 6 of 9 cells and 2 tilt ranges.

## v0.13.4 — 2026-10-20

### Fixed
- **A calibration is only applied to science stills of the size it was fitted on.** In lightweight camera mode (the Windows PC), Calibrate/Validate photos came from the ≤1080p stream while print stills are raw full-resolution frames, and the operator applied the calibration to every still regardless of size — wrong millimetres with no error, and Validate (same photo path as Calibrate) would still have passed. Now: Calibrate and Validate take their photo with the same full-resolution capture as print stills; a calibration session refuses photos of a second size; validation refuses a photo of another size; a print still of another size is stored but not measured, and its sidecar says why (`calibration.applied`, `skipped_reason`, the real `image_size`). The Calibrate and Validate pages show the photo size and warn when the science camera's resolution no longer matches the calibration.

## v0.13.3 — 2026-10-20

### Changed
- **The small calibration board can be cut round so it fits the build cylinder (~99.2 mm bore), or square.** It used to be cut only as a 96 mm square (135.8 mm across the corners), which can't go into the cylinder. The `small_cylinder` preset now defaults to a 98.5 mm circle (~0.4 mm clear a side after kerf) with the 64 mm pattern centred; the 50 mm scale bar and the label (which names the bar length) sit in the curved gaps, everything at least 1 mm inside the cut. The square cut stays available for sitting the board on the aluminium substrate, closer to the print plane (console: "cut shape: square / round"; API `cut_diameter_mm=0`). Any board can take a round cut; a circle too small for the pattern is refused with the diameter it would need.

## v0.13.2 — 2026-10-20

### Fixed
- **Calibration boards engrave as solid shapes, not a grid of outlines.** Each black area is now one filled shape (outer edge + holes for white bits) instead of one rectangle per marker bit (489 on the 5×7 board, now 39). A DXF board engraved on Trotec Ruby came out as empty outlined boxes because DXF rectangles carry no fill; the DXF now adds a solid hatch per area, and the SVG (filled shapes) is labelled as the recommended laser format. Squares that only touch at a corner stay separate shapes.

### Added
- **Caliper scale bar on calibration boards** (on by default): a 100 mm bar (50 mm on the small board) with 10 mm ticks in the top margin, so the engraved board's true size can be checked.

## v0.13.1 — 2026-09-23

### Fixed
- **The Mac's Recovery volume is no longer offered as an offload drive.** macOS mounts the APFS Recovery volume read-write under `/Volumes`, so it passed the drive filter and showed up next to real SSDs in Offload. Volumes macOS hides from Finder (`dontbrowse`) are now excluded.

## v0.13.0 — 2026-09-23

### Added
- **Lightweight camera mode** (Settings → Camera settings; on by default on Windows). For cameras that share a slow USB path — the lab PC runs both ELPs through a hub behind a USB-Ethernet adapter, where two streams at 1080p+ truncate frames. Live views run at 1280×720 @ 15 fps (measured clean for both cameras together), and every science still — during prints and Camera Studio snapshots — is taken at full resolution, lossless, with that camera alone: other live views pause for a moment and resume. Off (the Mac): full-quality streaming as before.
- **Camera views reconnect by themselves** when a stream drops (e.g. a cable pulled at a gantry end), with a visible message, instead of staying black until a reload.

### Changed
- **The print waits for each science still.** At a capture pose the print now holds until the operator has stored that still (or 10 s, then continues and logs `capture_missed`), instead of a fixed hold only. Prints with no camera capturing are never held; the existing capture hold still applies as the minimum settle.

## v0.12.1 — 2026-09-23

### Fixed
- **Truncated camera frames are refused, not stored.** A frame whose bottom never arrived over USB (torn rows, then a green band of unfilled data — seen with 20 MP YUY2 through a shared hub) used to pass the blank check and be saved as a science capture. The operator refuses it at every storage point and the browser tries its next grab.
- **Capture failures say why.** A failed science capture names each browser attempt's reason (photo / frame / video, blank or truncated) and the operator fallback's answer, instead of only "503 science capture service is not running".
- **Camera fps limits match the camera's real modes** (e.g. 4K uncompressed tops out at 23 fps), and Camera settings warns when an uncompressed mode needs more USB bandwidth than a shared hub carries.
- **No floating-point noise** in timeline, step and event-log numbers (7.5000000000000036 mm → 7.5 mm).

### Added
- Clicking the console ≠ operator badge explains the mismatch and gives the in-place update command for the operator's OS. The update banner uses the same command (re-running the installer would regenerate the macOS service file and drop its print-timing flags).

## v0.12.0 — 2026-09-23

### Added
- **Camera controls on the Mac.** macOS browsers expose none of a USB camera's controls, so the operator now reads and sets them directly (exposure, gain, brightness, contrast, saturation, hue, sharpness, gamma, white balance, backlight, power-line frequency, focus, zoom), with each control's real range and factory default.
- **Reset camera settings to default.** One button per camera clears the saved capture settings and sliders, returns the browser controls to auto, and (on the Mac) restores the camera's factory settings, reporting anything it couldn't reset.
- **Configure → Prime → Start.** A primed bed now belongs to the plan it was primed for and is used up by a print. The Print tab shows the three steps; START is blocked until the bed is primed and becomes "START ANYWAY…" when it was primed for a different plan or already used.

### Changed
- **Priming page redesign.** Every step is a numbered row of the moves it runs with the targets editable inline; a powder bar (needed vs in the feed) and one status line stay pinned at the top, Back/Next at the bottom.

### Fixed
- Running a priming move right after typing a new target could use the previously saved target; Run now always moves to the value shown.

## v0.11.1 — 2026-09-23

### Added
- **Powder budget before a print.** START checks the powder in the feed against what the print consumes. A short feed is refused with where it would stop ("stops after layer N of M"); a feed whose position can't be verified (not homed since power-on) needs an explicit confirmation. Starting anyway on a short feed stops the print safely when the powder runs out — the run-out guard now counts from the real feed position instead of assuming a full column.
- The Print tab shows a live powder line: enough / short / can't verify (with the reason).

### Fixed
- **Priming fill depth** ("paired to job") now sizes on the print's feed demand + the thick precoats' feed + margin. It used the build's total thickness, which under-fills by about half (the feed rises more than the build drops each layer) — the 2026-09-22 pyramid run ran out at layer ~52 of 184.

## v0.11.0 — 2026-09-23

### Added
- **Data offload:** verified copy or move of runs to an external drive; runs visible and viewable across local + mounted drives; restore a run from a drive back to local.
- **Printing:** opt-in absolute layer seat (no accumulating build-height error); timeline that follows the running step.
- **Pistons:** in-app backlash calibration with live plots, re-measure check, stable recommendation and saved history.
- **Cameras & calibration:** coverage-gated calibration with independent scale validation; automatic camera-center sweep; ignore cameras; Windows camera support.
- **Versioning:** `/api/health` reports the operator's git commit and the status bar always shows it.

### Changed
- Science stills are no longer stored twice when uncalibrated (~36% smaller runs); lighter overview frames; shorter default dwells.
- Alerts float over the page; archived jobs in their own section; 5 mm jog step; numbers without floating-point noise.
- Settings "Unattended science" tab renamed **Camera inventory**; ChArUco presets carry their board parameters into calibration, with the mm/px and bed-extent fields explained.

### Fixed
- Reveal on disk for runs on external drives; capture counts for WebP runs; sidecar lookups for deduplicated captures.
- Ignored cameras (e.g. the built-in FaceTime camera) are hidden everywhere, not just in Settings.
- Generating a large custom ChArUco board no longer overloads and kills the operator.

## v0.10.2 — 2026-09-18

### Fixed
- **Science capture no longer wakes iPhone Continuity Camera.** Browser capture stays bound to the assigned USB device ID, and the unsafe macOS OpenCV/AVFoundation index fallback is blocked because its indexes do not match USB/browser enumeration.
- **Empty captures cannot pass as successful science images.** Browser and operator paths reject black, white, and near-uniform frames before storage and surface a capture failure instead.
- **Camera permission checks never open an unspecified device.** Setup and the overview panel no longer use an unconstrained camera probe that macOS could route to an iPhone.

## v0.10.1 — 2026-09-18

### Fixed
- **Science capture ownership waits for a real frame.** A browser camera stream that opened but never produced decoded pixels used to heartbeat anyway, suppressing the operator fallback and losing that layer's capture. Ownership now begins only after a playable frame exists; a later browser capture failure hands the exact layer/stage back to the operator under a sequence guard.
- **Camera previews handle two identical cameras independently.** The dock live-feed selector has its own saved key and can no longer overwrite the overview role. Studio and Setup panes validate actual video, expose a useful error and retry action, and use lower-bandwidth previews without changing the saved scientific capture mode.
- **Release detection advances to v0.10.1.** The hosted console can now tell a v0.10.0 operator that this backend update is required.

## v0.8.4 — 2026-09-16

### Added
- **Camera hot-plug auto-reconnect (overview).** While a viewer is watching the overview live feed, unplugging the camera no longer kills the stream: after a sustained grab failure the `OverviewStreamer` closes the dead capture and rebuilds it via a factory that **re-resolves the camera's current device index** (macOS can hand out a different index on replug), retrying on a backoff until the camera returns — so unplug/replug recovers the feed by itself. A single transient grab failure is still tolerated (unchanged). (Science-capture reconnect is a follow-up.)

## v0.8.3 — 2026-09-16

### Added
- **Multi-axis homing (re-applied)** — `home()`/`home_all()` union into the pending-home set instead of overwriting it, so homing several axes in quick succession (or homing one while another is still in its homing window) references EVERY axis that homed, not just the last. This was shipped in v0.8.0, reverted in v0.8.1 during a hardware incident, and is now restored: that incident was the transient-read-timeout hard-fault (fixed in v0.8.2), not this change. Regression test re-added (`test_homing_axes_in_succession_all_get_referenced`).

## v0.8.2 — 2026-09-16

### Fixed
- **Operator no longer breaks all motion on a transient telemetry timeout** (critical). A single timed-out `/smartDrives/position` read hard-faulted the controller, which then re-fired `stop_all` every poll for as long as it saw motion — aborting even HMI-commanded moves (home / relative / absolute), until the operator was physically disconnected. Root cause: the read-failure path faulted on the FIRST failed read, bypassing the `stale_fault_s` blind-tolerance that `evaluate()` already applies to slow successful reads. Now a read failure only faults once the blind period exceeds `stale_fault_s`; a brief stall (e.g. the MachineMotion saturated by a sweep or the HMI) surfaces `read_error` and recovers on the next good read. Triggered 2026-09-16 by the piston-sweep load.

## v0.8.1 — 2026-09-16

### Fixed
- **Reverted the v0.8.0 multi-axis homing change** — the v0.8.0 union of `_homing_axes` (`home()`/`home_all()`) regressed homing on real hardware ("home values aren't getting written properly"). Restored the known-good v0.7.0 per-home overwrite to unblock the machine. The original concurrent-multi-axis homing edge (an earlier home dropped when a second is issued mid-window) is re-opened and will be fixed with a hardware-verified per-axis promotion model, not the coarse all-pending-at-once union. No other v0.8.0 feature is affected.

## v0.8.0 — 2026-09-16

### Fixed
- **Multi-axis homing no longer drops earlier homes** — pressing Home on several axes in quick succession (or homing one axis while another is still inside its homing window) referenced only the *last* axis; the earlier axes stayed "unreferenced" and lost their homed position. `control/controller.py` `home()`/`home_all()` now **union** into the pending-home set instead of overwriting it, so every axis that homes records its true homed position and stays referenced. Regression test in `test_controller.py` (home axis 1, then home axis 2 mid-window → both referenced).

### Added
- **Runs outcome status** — each run now carries a derived outcome, shown as a coloured chip on its list card and in the run detail. `recording/recorder.derive_run_status` maps a run's `events.json` labels to `finished` (green), `aborted` (warn), `fault`/e-stop (danger), `running`, `incomplete`, or `recorded` (verified against the real experiment set; an unknown/absent outcome never renders as success). `GET /api/recordings` carries the `status`, so the list needs no per-run event fetch.
- **Runs print-history thumbnails** — a run card shows the printed job's slicer preview when the run is linked to a job. Runs now record the selected job (`experiment.job_folder`/`job_name`) going forward; runs with no job (every existing run, and manual prints) show a neutral layer-stack placeholder — no fabricated image.
- **Reveal a run on disk** — `POST /api/recordings/{run}/reveal` opens the run's `metadata.json` in the OS file browser (the operator runs locally) and returns the absolute path; a "Reveal on disk" button on the run detail shows/opens it. Path resolution is guarded to the experiments root (traversal → 400).

### Changed
- **Layer-accuracy chart tolerance now reads as tolerance** — the per-layer build-piston chart drew a faint grey block above each bar for the ±tolerance band, which read as an unreached remainder even when the layer was on target. It is replaced by a solid target tick across each bar plus a capped ±tolerance error-bar whisker centred on the target — a range marker, not a "missed" box.
- **Setup page reorganised into a clear hierarchy** — the Setup tab is now three labelled tiers: **Guided setup** (the primary 7-step spine), **Review captures** (current-layer stills + capture browser), and **Calibration tools** (the capture-pose and manual raw-point calibrations, grouped and collapsed as a clearly-secondary tier). All existing functionality is preserved.
- **Run cards say "N layers"** instead of the ambiguous "N L" (which read as litres).

## v0.7.0 — 2026-09-16

### Added
- **Meteor printhead-firing readiness** — a pre-flight check so the operator never sweeps the printhead over a bed that will get no binder. `control/meteor.py` adds a `MeteorAdapter` interface with a real `HotFolderMeteorAdapter` (Meteor fires from the hot folder; `ready` only when the selected job is complete **and** under a watched root — absence, incompleteness, and an unwatched location are each a distinct non-ready reason, never a false green) plus a `SimulatedMeteorAdapter` for tests. `GET /api/meteor/status` reports readiness for the selected job (read-only — no motion, no firing). The Job tab's "job → motion" card now shows live **MetPrint firing** readiness in place of the old static "queue the TIFFs" placeholder. Design: `docs/superpowers/specs/2026-09-16-meteor-adapter-design.md`. Deferred (documented): the per-pass fire hook, the MachineMotion-output → Meteor external-PD trigger (blocked on two open hardware facts), and the PCMD_* control DLL (blocked on Windows + the Meteor SDK).

## v0.6.0 — 2026-09-16

### Added
- **Lane B deviation heatmap, end-to-end** — the Analysis tab now renders a per-layer CAD-vs-real deviation heatmap for an arbitrary part. `GET /api/analysis/{run}/lane-b?layer=N&folder=F` resolves the registered science capture and its CAD slice, extracts both outlines (Otsu, largest external contour — never a false empty shape), centroid-aligns the CAD to the print so the result is shape+size deviation independent of bed placement, and returns the signed deviation field plus the capture URL. The `LaneBCard` overlays a diverging blue→grey→red heatmap on the capture and shows mean|·| / RMS / max / area-ratio. Registration is centroid-translation only and its absolute numbers want validation on real on-powder captures.

## v0.5.0 — 2026-09-16

### Added
- **Live science-camera alignment stream** — the capture-pose calibration tool now streams live MJPEG from the science camera (`GET /api/vision/science/stream`, setup-only) under a start/stop toggle with the crosshair + circular-target overlay, so the overhead cam can be aimed smoothly before saving the capture pose.
- **Lane B deviation-field core** — `analysis/lane_b.py`: signed per-point CAD-vs-real deviation (the heatmap data) + summary stats (mean|·|, RMS, max, area ratio) for an arbitrary printed part vs its CAD slice. Pure + tested; the capture/CAD extraction + Analysis heatmap overlay are the next integration step (need real captures).

## v0.4.1 — 2026-09-16

### Added
- **Capture-pose calibration** — a Setup-tab aid to aim the overhead science camera over the bed: grab an on-demand science frame (`GET /api/vision/science/frame.jpg`), a centred crosshair + circular-target overlay, recoater jog, and a "Set capture pose" button that saves the recoater position as `capture_recoater_mm`.

## v0.4.0 — 2026-09-16

### Added
- **Camera-enabled print routine** — the overhead science camera (on the recoater gantry) can
  capture every layer: with `capture_stages` on and `capture_recoater_mm` set, each layer drives the
  recoater to a capture pose over the bed, dwells `capture_settle_s` to settle, then shoots the fresh
  layer at the constant recoat plane. `capture_recoater_mm = 0` keeps the fixed-camera behaviour.
  Both settings editable in Print Parameters → advanced.

### Fixed
- **Settled-phase layer accuracy** — per-layer build-piston height is sampled at the next layer's
  start (piston at rest), not at the completion instant mid pre-heater-swing. Proven on a real run:
  the earlier "0 then double" (±200 µm on two layers) was a measurement-sampling artifact; the piston
  hit its 0.2 mm target every layer.

## v0.3.1 — 2026-09-16

### Added
- **Actual-thickness-vs-target chart** on the Runs page (replaces the per-layer deviation scatter):
  each layer's actual build-piston thickness as a bar against its commanded target tick with a
  ±tolerance band — a dropped (empty bar) or doubled layer is obvious at a glance.

### Fixed
- **Run-scoped event log** — the Runs event log shows the selected run's own `events.json` instead
  of the live session feed (which looked like it "disappeared" after an operator restart).

## v0.3.0 — 2026-09-15

Reliability, diagnostics, and data-forward run analysis.

### Fixed
- **E-stop no longer undefines motor positions.** An MM2 e-stop is Safe-Torque-Off (cuts motor
  torque, not the encoder); referenced positions now survive it. Regression test pinned.
- **Feed piston drops before the recoater on printing layers.** The recoater repositioned to the
  spread start at layer end, so the anti-backlash preload landed too late; it now repositions at
  layer start, after the preload.
- **Build-piston deviation chart populates** — `layer_accuracy.csv` is served again.

### Added
- **Reference-at-current** — re-reference every axis at its current position without homing, for
  recovery after an e-stop/restart when the machine kept power.
- **One-click operator restart** — top-bar button; re-execs the operator in place.
- **Runs analysis plots** — cumulative build height (commanded vs actual), per-axis activity
  timeline, hover readouts; calm, data-forward styling.
- **Analysis tab** lists only runs with vision captures (`capture_count`).
- **Full Print Parameters surface** — per-axis speed/accel for all phases, heater accel, machine
  geometry positions, timing; most-used up top, the rest in an advanced section.
- **Build-piston characterization sweep** (`backend/scripts/piston_sweep.py`) — diagnostic to find
  deterministic per-step position errors (the "one layer zero, next layer double" effect).

### Performance
- **Faster choreography** — move-started detection lets a wait end as soon as the move completes
  instead of always sitting out the `min_wait_s` floor (default lowered 0.5→0.25 s, tunable via
  `--print-min-wait`). Removes several seconds of dead time per layer.

## v0.2.0 and earlier

Pre-changelog. See the git history for the console redesign, recording/vision, priming, and the
initial choreography work.
