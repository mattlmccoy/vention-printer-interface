/** User-visible console changelog (#16). Newest release first. Versions track the single-source
 *  backend __version__ (baked into the build as __APP_VERSION__ and used by UpdateBanner): when you
 *  ship a meaningful change, bump backend __version__ AND add the matching entry at the TOP here, so
 *  the version the user sees actually moves — not only when the operator is separately updated. */

export interface Release {
  version: string;
  date: string; // ISO yyyy-mm-dd
  changes: string[];
}

export const CHANGELOG: Release[] = [
  {
    version: "0.83.0",
    date: "2026-12-29",
    changes: [
      "Added: Settings → Even lighting. One photo of plain white paper measures how uneven the light on the bed is (left to right, shadows, edge tint), and later science photos are corrected for it. The photo as taken is kept unchanged beside the corrected one.",
      "Printed powder, marks, and photos that are too bright or too dark are refused, so stray ink is never mistaken for shadow and hidden. Each photo records whether the correction was applied, and why not if it wasn't.",
    ],
  },
  {
    version: "0.82.0",
    date: "2026-12-29",
    changes: [
      "Added: the science camera is locked during a print. White balance, exposure and focus are held at the same values for every photo, so colors and brightness no longer drift between layers. Values saved in Camera settings are used if there are any; otherwise white balance is 4650 K and exposure is set on the first photo.",
      "Added: each science photo saves the camera values read back, whether each one locked, and the photo's measured color. A value the camera won't report (gain, in the browser) is saved as unknown.",
      "Added: a warning when the camera refuses a setting, when a photo's color or brightness changes from the print's first photo, or when the photo size doesn't match the bed calibration. The print continues.",
      "Fixed: saving a science photo no longer freezes the operator. A full-size (5120x3840) save took several seconds, and until it finished nothing else was answered, including the on-screen E-STOP.",
    ],
  },
  {
    version: "0.81.1",
    date: "2026-12-29",
    changes: [
      "Fixed: an error Meteor keeps repeating is one row with a count and the time it was last seen, in the run's events, the live event log and the Health tab. One overnight run had logged 2.2 million lines (618 MB) for 24 different messages.",
      "Fixed: a flood of repeats can no longer push a different Meteor error out before the operator reads it. Pause on error still acts on every new occurrence.",
    ],
  },
  {
    version: "0.81.0",
    date: "2026-12-22",
    changes: [
      "Added: every jet pass logs the head's drive voltage and temperature in the run's events, so a misfiring layer can be matched to the head's state. A failed read is noted and never stops the print.",
      "Added: overlap moves toggle in Print settings (off by default). On, the printhead starts its pass while the recoater is still returning home, as before 0.49.0; it skips the feed clearance drop.",
      "Changed: turning single-step on during a running print now asks for confirmation first.",
    ],
  },
  {
    version: "0.80.0",
    date: "2026-12-21",
    changes: [
      "Fixed: science stills no longer drag the green part. After each jet the build drops by the camera clearance (Print Parameters, default 1 mm) before the camera move, the recoater goes on out to the spread start, then the build seats back up to the next layer plane. 0 turns it off.",
      "Fixed: START no longer overwrites the layer height picked on the Print page with the job's slicer height (0.2 mm picked, it printed at 0.1 mm). It now restores only the job's layer count.",
      "Fixed: auto spits fire with the spittoon set to 0 mm. The head never reaches 0 mm mid-print, so a spittoon below the printhead home (5 mm) now uses the home, for the move and the spit check.",
      "Fixed: the printing feed ratio in Print Parameters reads the layer height picked on the Print page (0.2 mm layers showed the 0.1 mm ratio).",
    ],
  },
  {
    version: "0.79.1",
    date: "2026-12-21",
    changes: [
      "Fixed: stopping a print while the head was parked for nozzle maintenance left no RESUME and no DONE, so the axes stayed locked. DONE now shows and works whenever there's no paused print to resume.",
      "Fixed: UNBLOCK at max voltage stopped at 0 bursts when a head's limit fell between Meteor's 0.1 V steps (set 26.65 V, read back 26.7 V). It now steps down to the 0.1 V below the limit, so the head never sits above it.",
    ],
  },
  {
    version: "0.79.0",
    date: "2026-12-18",
    changes: [
      "Waveform library preload: on start-up (and with Install library on Meteor › Nozzles) every waveform in the shared waveforms folder gets its own Meteor slot, once. The print slot is never touched.",
      "UNBLOCK uses the waveform named for it in the waveform specs and says which one. If that waveform was installed after MetPrint started, the press restarts MetPrint first (about 30 s), then runs.",
      "Fixed: Setup › Waveforms › Choose… now lists the shared waveform library and \"From this computer…\", so Add slot works. A slot that's already used is refused.",
      "IDS panel says flow and vac (was recirc drive and vacuum).",
    ],
  },
  {
    version: "0.78.0",
    date: "2026-12-17",
    changes: [
      "Ink delivery (IDS) panel in the right dock, and an IDS segment in the status bar: fluid and aux heater temperature, vacuum and setpoint, weir, weir overflow and input pump. Weir overflow up shows red (R17 cuts vacuum); down is normal.",
      "RUN, STOP, STOP & DRAIN, ALL OFF, the four setpoints and smooth temperature control from the console, once \"Allow printer console control\" is switched on in the IDS GUI. Every command waits for the IDS GUI's answer.",
      "The IDS GUI (github.io) reaches this console through the operator: it posts its status to /api/ids/bridge every second and picks up queued commands there.",
    ],
  },
  {
    version: "0.77.0",
    date: "2026-12-17",
    changes: [
      "IDS look (Settings › Display › Appearance) switches the console to the style of the Ink Delivery System GUI (navy-grey, blue accent, sans labels, underlined tabs, value tiles). Same layout and features; Classic is one click back. The dark/light theme is there too.",
      "Meteor page is more compact: tighter cards, notes behind ⓘ, Spit / Clean / Unblock as one row each, and a one-line Mute list when nothing is muted.",
    ],
  },
  {
    version: "0.76.0",
    date: "2026-12-17",
    changes: [
      "UNBLOCK is one press (Meteor › Nozzles and the quick-actions bar). It parks over the spittoon, then runs 5 bursts on the binary waveform at about 44 kHz, with each head at its own voltage limit. It stops at 45 °C and puts everything back afterwards. The hand-tuned controls are under Advanced.",
      "Load waveform… works: pick the waveform's .txt and .plt from your computer. It is copied beside Meteor's config and put in a free slot; restart MetPrint once to use it.",
    ],
  },
  {
    version: "0.75.0",
    date: "2026-12-17",
    changes: [
      "Waveform inspector (Meteor › Setup): each waveform slot's grey levels, drop size, clock, and the fastest it can fire (Xaar's formula). Clock periods come from a list kept on the lab PC (not in the public code); an unknown waveform asks for its clock.",
      "Overclock warnings that explain themselves. A frequency above the print waveform's limit says why it's a problem (the head may skip fires, so you get fewer drops, not more) and what to do, with a one-click fix. CLEAN, the spit/tickle frequency and the Jet & clean window all check it; going above it needs a confirm. Quick clean now defaults to 7 kHz.",
      "Unblocker (Meteor › Nozzles): bursts of spits on every nozzle over the spittoon. Presets R1 (print waveform, 7.0 kHz, stepped voltage), R2 (binary library waveform, 44 kHz), R2b (3-level, 22 kHz) and R0 (control). Shows the ink estimate first. Stops at 45 °C, on an unreadable temperature or on a Meteor error, and puts the voltage, frequency and waveform back however it ends.",
      "Agitate: idle tickle at 5 kHz or less to keep ink moving in the nozzles.",
    ],
  },
  {
    version: "0.74.1",
    date: "2026-12-17",
    changes: [
      "Runs page lighter on the lab PC: the stills grid shows small thumbnails (made once, cached with the run) that load as you scroll; the full-resolution still only loads when you open it. The run list no longer reads every run's whole telemetry log to show its duration.",
    ],
  },
  {
    version: "0.74.0",
    date: "2026-12-17",
    changes: [
      "Fixed: auto-spit (and the manual spit/clean with no print running) fired on a printhead that wasn't homed after the MachineMotion was powered on. Its drives read ~0 mm (the spittoon) wherever the head really is. Now they wait until the printhead is homed. Jet & clean's JET/CLEAN still work anywhere.",
      "Nozzle maintenance locks the axes: no jog, move, home, park or backlash run until DONE (or RESUME during a print). Stop motion always works. Control's jog buttons and the quick-actions bar show it.",
      "NOZZLE MAINTENANCE / DONE are in the quick-actions bar (Print, Priming, Control, Meteor) when no print is running.",
    ],
  },
  {
    version: "0.73.1",
    date: "2026-12-16",
    changes: [
      "Fixed: the Runs page froze the whole console for long prints (the selected run's motion log was re-read on every screen update). It now reads it once and draws a thinned chart that keeps the peaks.",
    ],
  },
  {
    version: "0.73.0",
    date: "2026-12-16",
    changes: [
      "Science prints: printed layer 1 now also stops at the capture position for a still of the precoated bed before its build drop and recoat, like every later layer (only with post-jet stills and a capture position set).",
      "The console is now called RFAM Printerface (title bar, browser tab, RFAM Suite card). Commands, URL and settings are unchanged.",
      "NOZZLE MAINTENANCE works with no print running too: heater off, printhead to the maintenance position (Print settings › printhead). DONE brings the head back to where it was. A print can't start while the head is parked.",
      "Jet & clean window: a collapsible 'Maintenance & auto-spit' section (NOZZLE MAINTENANCE and the idle auto-spit switch), closed by default and remembered. While the head is parked, DONE stays visible even when it's collapsed.",
    ],
  },
  {
    version: "0.72.0",
    date: "2026-12-15",
    changes: [
      "Jet & clean can sit in the right sidebar (⇥ in its title; ⇱ floats it again), and its jet count, clean time and frequency are remembered as you type. The Meteor tab's spit & clean card shares those values.",
      "Print › Nozzle spitting card laid out as one setting per line, units next to each box.",
      "RFAM Suite: new 'Relay to the lab PC' setting. Pick the lab's 'VPI remote link.html' and this computer's console drives the lab PC (Meteor included) through its remote access.",
      "Fixed: an operator that never ran remote access wrote 'Remote access to the lab PC is off' into its link file when it stopped.",
    ],
  },
  {
    version: "0.71.0",
    date: "2026-12-15",
    changes: [
      "Jet & clean window (nozzle button in the top bar): a big JET with a count, and CLEAN with time and frequency. Fires wherever the head is stopped, no spittoon check, no confirm. Drag it anywhere; it snaps to the right edge.",
    ],
  },
  {
    version: "0.70.0",
    date: "2026-12-15",
    changes: [
      "Routine parameters › nozzle spitting & purge: prime before a pass (count × repeats, spits apart) and keep-wet spits (count, every N s) are now edited and saved with the rest of the print settings.",
    ],
  },
  {
    version: "0.69.0",
    date: "2026-12-15",
    changes: [
      "Print › NOZZLE MAINTENANCE: finishes a pass in flight, pauses everything, heater off, printhead to 250 mm; RESUME primes at the spittoon, returns the head and carries on.",
    ],
  },
  {
    version: "0.68.0",
    date: "2026-12-15",
    changes: [
      "Print › Nozzle spitting: prime before a pass N spits × 1–10 times (new), then-wait, and keep-wet between layers with its own count (new), all in one card.",
    ],
  },
  {
    version: "0.67.0",
    date: "2026-12-15",
    changes: [
      "Interlayer spits: between layers the printhead waits over the spittoon and spits every 2.5 s (Print › Prep spit › \"…and again every N s\"; 0 = off), never while a page is armed.",
    ],
  },
  {
    version: "0.66.0",
    date: "2026-12-15",
    changes: [
      "Print › Placement: \"Send Image X to Meteor now\" writes the job's Image X immediately and shows Meteor's read-back.",
    ],
  },
  {
    version: "0.65.0",
    date: "2026-12-15",
    changes: [
      "Every job is centered automatically: once the ruler is saved, VPI sets Meteor's Image X for each job at print start (no switch, no per-job typing).",
      "A page wider than the bore warns instead of blocking the print (blank margin around a smaller part).",
    ],
  },
  {
    version: "0.64.0",
    date: "2026-12-15",
    changes: [
      "The placement ruler (and other paper prints) sends the printhead home after a Meteor fault instead of leaving it over the bed.",
    ],
  },
  {
    version: "0.63.0",
    date: "2026-12-15",
    changes: [
      "A ruler that printed can be read even if Meteor never reported it printed: \"The ruler is on the paper · read it anyway\".",
    ],
  },
  {
    version: "0.62.0",
    date: "2026-12-15",
    changes: [
      "The placement ruler prints every time: one ruler job per revision, reused on every print (MetPrint refused duplicate PLACEMENTRULER copies); old rulers are cleared.",
      "VPI never changes Meteor's Image X/Y (set them in MetIndustrial): the ruler prints at Meteor's own Image X, and Print shows where the part lands and which Image X would center it.",
    ],
  },
  {
    version: "0.61.0",
    date: "2026-12-15",
    changes: [
      "A ruler print that failed (e.g. the spit was refused before jetting) now says why and blocks saving, instead of asking you to read a blank page.",
    ],
  },
  {
    version: "0.60.0",
    date: "2026-12-15",
    changes: [
      "Print settings stick: forms save only what you changed and keep unsaved edits when the page reloads, so a save can no longer put back older values.",
    ],
  },
  {
    version: "0.59.0",
    date: "2026-12-15",
    changes: [
      "Spit 1500 per nozzle at each purge window by default under Meteor control (a saved plan keeps its own count; 0 turns it off).",
    ],
  },
  {
    version: "0.58.0",
    date: "2026-12-15",
    changes: [
      "The placement ruler prints right way up, with its 0 in the middle of the page so the reading is right whichever way a page prints. Measure placement again if you saved it from an upside-down ruler.",
      "Saving a placement calibration turns on \"set Meteor's Image X at print start\", so Print stops saying Meteor's Image X differs.",
    ],
  },
  {
    version: "0.57.0",
    date: "2026-12-15",
    changes: [
      "The step-by-step Priming page follows the flipped bed: build on motor 2, feed on motor 1, spreading between the measured flipped positions.",
      "A flipped paper test only needs the jet end measured.",
    ],
  },
  {
    version: "0.56.0",
    date: "2026-12-15",
    changes: [
      "Placement ruler: Settings › Calibration › Placement › Print ruler. Tape paper over the cylinder, the console prints a numbered ruler on it (only the printhead moves), you tap the number in the middle of the cylinder (and optionally each edge) and save.",
      "Placement is saved separately for the standard and flipped bed layouts; a flipped print with automatic placement can start once the flipped bed is calibrated.",
      "The older placement methods moved under \"Other ways\"; American spelling in the placement screens.",
      "Fixed: a paper print's layer counter no longer counts precoat/postcoat layers that paper mode never prints.",
    ],
  },
  {
    version: "0.55.0",
    date: "2026-12-15",
    changes: [
      "Shared settings across computers: print settings, priming, speed limits, calibrations and camera settings are kept in a shared Dropbox folder next to the Hot Folder, so every computer uses the same ones. Changes from another computer are taken automatically, never during a print.",
      "Camera settings are kept on the operator, not in each browser.",
      "Settings › Data and access › Shared settings shows the shared folder and each item's state.",
      "Save settings… / Load settings… in Routine parameters; every run's folder (and zip) now carries a loadable print_settings.json.",
    ],
  },
  {
    version: "0.54.0",
    date: "2026-12-14",
    changes: [
      "Flipped bed layout (prototype, off by default): Routine parameters › bed layout › flipped builds in the LEFT cylinder (motor 2) and feeds from the middle one (motor 1); the recoater spreads right to left and the printhead jets only over the left cylinder.",
      "Measure the flipped spread start/end, camera pose and jet end by jogging — a flipped print won't start until they're set. The Print page shows a FLIPPED BED badge.",
    ],
  },
  {
    version: "0.53.0",
    date: "2026-12-14",
    changes: [
      "Priming step by step: the recoater now moves to its start (past the feed) at the start of Open feed cavity, before any powder is poured, so it can't push the powder off the printer.",
      "Load powder checks the recoater is homed and at its start before you pour; otherwise it says \"Don't pour yet\" and shows the move to run.",
    ],
  },
  {
    version: "0.52.0",
    date: "2026-12-14",
    changes: [
      "New Settings › Machine › Speed limits: set each axis's max speed and acceleration (every jog and print speed is clamped to these — a print speed above the limit snaps back to it).",
      "The recoater limit can go up to 400 mm/s (was capped at 300). The printhead stays capped at 300.",
    ],
  },
  {
    version: "0.51.0",
    date: "2026-12-14",
    changes: [
      "The Print page warns when the thin precoat or printing phase feeds less than 2x its build drop (1:1 short-shots the build), under the powder line and in the START confirmation.",
      "Routine parameters label each feed by the phase it feeds (thin precoat / printing · feed per layer) and show its ratio to that phase's build drop.",
    ],
  },
  {
    version: "0.50.0",
    date: "2026-12-14",
    changes: [
      "Tall jobs pause for a feed refill instead of stopping: when the powder is about to run out, the feed lowers to its max and the print waits for you to top it up and Resume.",
      "The powder line counts the refill pauses a job needs; a paused refill shows its instruction next to RESUME.",
      "Priming's job-sized fill is capped at the feed's max travel (about 84 mm), not 145 mm.",
    ],
  },
  {
    version: "0.49.0",
    date: "2026-12-14",
    changes: [
      "After each printing layer's spread, the feed piston drops 0.5 mm (Feed clearance, Routine parameters) before the printhead passes over it, and the next feed-up adds it back. The jet now waits for the spread to finish.",
      "Selecting a job sliced at 0.1 mm (or 0.2, 0.3...) now sets the print's layer drop as well as its layer count.",
      "Science stills no longer add a fixed capture hold: the print still waits at the pose until each still is stored, but not a second longer.",
    ],
  },
  {
    version: "0.48.0",
    date: "2026-12-11",
    changes: [
      "Priming drops the build piston 1 mm (Settle drop) right after raising it, so the print's first precoat no longer flips its direction and sinks the plane.",
      "Imaged layers no longer do a 0.1 mm up-seat: every build piston move in a print stays on the downstroke.",
      "Every job is queued centred across the print bar (Meteor Y offset mode \"centre\"), whatever MetPrint's own setting says.",
    ],
  },
  {
    version: "0.47.0",
    date: "2026-12-11",
    changes: [
      "Head voltage limit: Meteor › Waveforms caps each head so no ASIC (voltage + row offset + trim) passes the Aquinox's 29 V maximum, live changes over it are refused, and Print and Runs warn when a saved voltage is over.",
    ],
  },
  {
    version: "0.46.0",
    date: "2026-12-11",
    changes: [
      "Fixed: Park & spit could fire while the printhead was still moving toward the spittoon; a move now counts as moving until the machine confirms it stopped.",
      "Edit page: drag boxes between columns on Meteor, Print, Control and Runs; remembered per page on this computer.",
      "Balanced default layouts; Meteor › Nozzles › Mute folds to one line per head.",
      "Quick actions: Home recoater, Stop motion (asks first during a print), and Heater off / Cancel clean / Clear fault only when they apply. Hide any of them per page in Edit page.",
    ],
  },
  {
    version: "0.45.0",
    date: "2026-12-10",
    changes: [
      "Meteor is 4 tabs: Printing, Nozzles, Heads, Setup.",
      "Placement calibration moved to Settings › Calibration (plain steps); Print shows one placement line.",
      "Quick actions (spit, clean, park at spittoon, home printhead) on Print, Priming, Control and Meteor.",
      "Control: the recoater's jog buttons now read ◀ then ▶ like the printhead's; each still moves the right way.",
    ],
  },
  {
    version: "0.44.0",
    date: "2026-12-10",
    changes: [
      "Experimental: jet page 2 on the return pass (Print › speeds and positions › page 2 on return). Off by default — check on paper first.",
    ],
  },
  {
    version: "0.43.0",
    date: "2026-12-10",
    changes: [
      "Paper mode on Print: only the printhead gantry moves (no pistons, recoater, feed or heater), printing layers only, no primed bed needed.",
      "Idle auto-spit (Meteor › Operate): while parked over the spittoon, spit N per nozzle every T seconds — never moves the head, never during a print.",
      "\"Prep spit before each layer\" is now on the Print start card.",
    ],
  },
  {
    version: "0.42.2",
    date: "2026-12-10",
    changes: [
      "Priming is less crowded: a one-line live strip (details on hover), no repeated cards, more even spacing.",
    ],
  },
  {
    version: "0.42.1",
    date: "2026-12-10",
    changes: [
      "Jog buttons show their step (\"◀ 10 mm\") instead of \"home\", and the real Home button now says \"⌂ Home\".",
      "After choosing a job, Next goes to Priming (it skipped straight to Print).",
      "Fewer harmless MetIndustrial error lines during a Meteor-controlled print (swath details are asked once per job; a finished job isn't deleted twice).",
    ],
  },
  {
    version: "0.42.0",
    date: "2026-12-09",
    changes: [
      "Every print records the head setup it ran with (waveform, palette, head and channel voltages, from Meteor's cfg) and the Runs page shows it, e.g. \"HDC 1:1 · GC44-Aquinox6-7LCB · 27 V\".",
    ],
  },
  {
    version: "0.41.2",
    date: "2026-12-09",
    changes: [
      "Prints with Meteor control on no longer fail at \"queue job on Meteor\" with FileExist: when MetIndustrial's hot folder already holds the job, VPI queues it by its group name (e.g. PASSTEST_ORDER), and refuses to start if that name is in more than one folder.",
    ],
  },
  {
    version: "0.41.1",
    date: "2026-12-09",
    changes: [
      "A print with Meteor control off no longer starts silently: when the Remote API is connected, the Start card warns that VPI won't queue the job in MetIndustrial (so nothing jets) and offers a button to turn Meteor control on.",
    ],
  },
  {
    version: "0.41.0",
    date: "2026-12-09",
    changes: [
      "Printing without the PD sensor: with page trigger \"software PD at the park\", every pass parks at one known position, VPI checks it's stopped there (± 0.25 mm), then fires the product detect, so each pass is counted on the encoder from the same place. Jobs with several pages per layer now print under Meteor control, one page per jet pass. Placement counts Image X from the park.",
    ],
  },
  {
    version: "0.40.0",
    date: "2026-12-10",
    changes: [
      "Priming is rebuilt: a live strip (feed powder vs need, piston positions, primed bed, routine state) and a red alert when the feed is short. The six steps run across the top with live results, and each move gets its own row.",
      "Priming's parameters, automatic routine and primed bed sit beside every step, and an Automatic mode shows the whole routine in order.",
    ],
  },
  {
    version: "0.39.1",
    date: "2026-12-10",
    changes: [
      "\"Up to date\" now checks the latest release on GitHub, so a page a computer serves itself (like the lab PC's) can no longer call an old version up to date. Settings → Update shows the latest version on GitHub.",
      "The Meteor page now fills the width like the other pages.",
      "Meteor's Refresh and Restart buttons are full size again.",
    ],
  },
  {
    version: "0.39.0",
    date: "2026-12-09",
    changes: [
      "Placement in the cylinder (Print): Meteor's Image X is worked out from the measured PD-to-cylinder-edge distance plus where the job's part sits (centred by default), corrected for the encoder scale, and set and read back at print start. Runs' encoder report now shows where the product-detect sensor fires.",
    ],
  },
  {
    version: "0.38.3",
    date: "2026-12-10",
    changes: [
      "E-STOP no longer runs off the right edge on narrower windows: the top bar now tightens and hides the wordmark first, and E-STOP stays fully visible down to 800 px.",
    ],
  },
  {
    version: "0.38.2",
    date: "2026-12-10",
    changes: [
      "RFAM Suite's Builds tab can hand a job straight to the printer: the console opens on Job with that job selected.",
    ],
  },
  {
    version: "0.38.1",
    date: "2026-12-09",
    changes: [
      "The update banner (and the folders banner) is now a row above the console instead of floating over the top bar and the Meteor tabs.",
    ],
  },
  {
    version: "0.38.0",
    date: "2026-12-09",
    changes: [
      "Meteor is now 5 tabs (Live, Operate, Health, Nozzles, Setup) with the same layout on each: status strip, four key figures, then the main column beside a side column.",
      "Each Meteor tab starts with four key figures read live from Meteor (e.g. Live: layer, swaths, fire frequency, encoder fit). Unknown values show \"—\" with the reason.",
      "Nothing was removed: every Meteor control is still there. The encoder calibration sweep moved to Setup; head voltages and missing nozzles sit in Nozzles.",
    ],
  },
  {
    version: "0.37.3",
    date: "2026-12-09",
    changes: [
      "Two-stroke jobs (pages_per_layer 2): the Job tab shows stroke 1 of each layer instead of treating every page as a layer, the card says how many pages per layer, and a job is complete only when every stroke page is there.",
      "Meteor control refuses two-stroke jobs (it would print each stroke as its own layer); print them in MetPrint hot-folder mode with that many jet passes.",
    ],
  },
  {
    version: "0.37.2",
    date: "2026-12-09",
    changes: [
      "Meteor page: scrolls (nothing cut off at the bottom), stays in its column instead of sliding under the dock, and its tabs wrap so all seven are visible.",
      "Meteor tabs keep their data and state when you switch away and back (no reload flash); hidden tabs stop polling the lab PC, and each tab opens at the top.",
    ],
  },
  {
    version: "0.37.1",
    date: "2026-12-09",
    changes: [
      "On a relay computer, the version badge, update banner and Settings → Update compare the console with the operator on THIS computer again (not the lab PC behind it). The lab PC shows as a separate \"needs updating\" indicator.",
      "On a relay Mac, Settings → Update's full-install command keeps relay mode (it passes the relay link to the installer).",
    ],
  },
  {
    version: "0.37.0",
    date: "2026-12-09",
    changes: [
      "Calibrate encoder vs gantry (Meteor › Live swaths): a sweep moves only the printhead gantry, with the recoater docked at home and checked before every move, and fits Meteor's encoder to MachineMotion. Its result can be saved as the calibration. Telemetry now records when positions were read, and the encoder report gives ± uncertainties for scale and backlash (from paired stops).",
    ],
  },
  {
    version: "0.36.0",
    date: "2026-12-09",
    changes: [
      "Encoder vs gantry: Meteor › Live swaths shows the encoder's position, speed, acceleration and fire frequency next to the printhead gantry, with the drift between them; Runs adds a report per run (scale, time lag, backlash, error along the axis, speed and acceleration per pass) and can save it as VPI's encoder calibration. Reads only.",
    ],
  },
  {
    version: "0.35.2",
    date: "2026-12-09",
    changes: [
      "Through a relay computer, the update banner now says which machine is out of date (the lab PC or the relay itself) and gives each its own command, instead of showing the lab PC's Windows command as if it were for this computer.",
    ],
  },
  {
    version: "0.35.1",
    date: "2026-12-09",
    changes: [
      "Print is back to its previous layout while a better redesign is worked out; every control is where it was before 0.35.0.",
    ],
  },
  {
    version: "0.35.0",
    date: "2026-12-09",
    changes: [
      "Print puts live readiness first: one header with the job, layers, height, time, heater and powder in the feed vs. needed, plus Choose a job / Save changes / Start; readiness as one strip of chips (a tick when fine, the reason and fix button when not). The Build stack visualizer, where the bed was primed, the pistons now, the run options and the nozzle card sit beside the everyday settings. Every control is still there.",
    ],
  },
  {
    version: "0.34.0",
    date: "2026-12-09",
    changes: [
      "Analysis → Nozzle check: make a ladder test job (every nozzle prints its own dash), print it, find the nozzles that left no dash, and add them to Meteor's missing-nozzle list.",
    ],
  },
  {
    version: "0.33.0",
    date: "2026-12-09",
    changes: [
      "Meteor → Operate → Outputs: name the controller's four spare outputs, switch them by hand, or let a rule drive them (on while printing / during a timed clean).",
    ],
  },
  {
    version: "0.32.0",
    date: "2026-12-09",
    changes: [
      "Meteor → Nozzle coverage: which head nozzles each layer of a job uses, and where missing nozzles (Meteor's list or a what-if list) would hit the part.",
      "Meteor → Printhead live: what the head is printing now (layer, slice, nozzle band, swaths) beside its health (temperature, errors, mute, watchdog, fire frequency).",
    ],
  },
  {
    version: "0.31.0",
    date: "2026-12-09",
    changes: [
      "Analysis → Diff map: the amplified difference between two bed photos (two stages of a layer, or layer vs the previous layer), with a per-layer change strip to find outliers. Works on every recorded run, no calibration needed.",
    ],
  },
  {
    version: "0.30.0",
    date: "2026-12-09",
    changes: [
      "Analysis → Print check: per layer, where binder landed (before/after-jetting photos) vs the slice: coverage, overspray, coverage per Meteor swath and streaks along the scan (dead nozzle groups). Says \"no binder visible\" when the photos can't show binder.",
      "Meteor's swath list is saved with each run, per layer, during Meteor-driven prints.",
    ],
  },
  {
    version: "0.29.1",
    date: "2026-12-09",
    changes: [
      "Mac service installer: waits for the old service to stop before starting the new one, and says if it didn't start (it used to report success after launchd refused).",
    ],
  },
  {
    version: "0.29.0",
    date: "2026-12-09",
    changes: [
      "Settings is now grouped lists, like macOS System Settings: Calibration (in first-time order), Cameras, Machine, and Data and access. Every row shows its live status (calibration date, last validation vs. the 0.05 mm target, piston maxes, remote access, run drive, update), and a line at the top says what needs attention. Opening a row shows the same panel as before, with a list beside it and ‹ All settings to go back.",
    ],
  },
  {
    version: "0.28.0",
    date: "2026-12-09",
    changes: [
      "Meteor → Operate → Mute: blank head rows 1–2, rows 3–4 or the whole head, even mid-print, until unmuted; a banner shows while anything prints blank.",
      "Optional: E-STOP also blanks the heads, aborts the Meteor job and powers the heads off, alongside stopping the gantry (Operate → Mute → E-STOP).",
    ],
  },
  {
    version: "0.27.0",
    date: "2026-12-09",
    changes: [
      "Use the lab PC from another computer without the Cloudflare page: vpi-serve --relay <VPI remote link.html> makes that computer's operator follow the lab's current link from Dropbox, log in with a saved passcode and forward everything, so its usual console drives the lab PC.",
    ],
  },
  {
    version: "0.26.0",
    date: "2026-12-09",
    changes: [
      "Meteor → Head health: head temperatures over the last hour, PrintEngine errors with what VPI did, rules that pause the print on an error or when a head is too hot, and a head-power watchdog that turns the heads off if the operator stops.",
      "Meteor → Live swaths: the current job's swaths (printed, printing, waiting), the encoder's fire frequency and position, and Meteor's job events, live.",
    ],
  },
  {
    version: "0.25.1",
    date: "2026-12-09",
    changes: [
      "When the browser sees no camera, the camera prompt now asks the operator's PC whether Windows can see the cameras. If their USB connection has failed (error code 43, \"device descriptor request failed\"), it says so, says when the cameras were last seen and what to replug, instead of pointing at browser permissions that can't help.",
    ],
  },
  {
    version: "0.25.0",
    date: "2026-12-08",
    changes: [
      "Drive the lab PC's Meteor from another computer: start the operator with --meteor-host <lab PC>, plus --meteor-path-map so MetPrint can open print jobs queued from there. The Meteor tab shows which host it drives.",
      "vpi-serve, vpi-probe and vpi-monitor run from any folder after install.sh / install.ps1, and the installers keep the Meteor host for the background service.",
      "Settings → Update & install shows the operator's version and, any time, the update command (the one the out-of-date banner shows), the full reinstall and the commands-only install, for each OS.",
    ],
  },
  {
    version: "0.24.0",
    date: "2026-12-08",
    changes: [
      "New Meteor tab: spit (count, head, frequency) and timed clean, head power, idle tickle, Meteor queue, live head voltages and missing nozzles, and per-head waveform selection saved to the Meteor config. Needs the operator started with --meteor-host localhost.",
      "Every spit is interlocked to the printhead being stopped over the spittoon (the purge position). Mid-print, a spit is queued for the next spittoon stop.",
      "Opt-in Meteor control of a print: queue the job on Meteor, spit on the purge schedule, trigger each page and confirm it printed before the next recoat, so a missed page stops the print.",
    ],
  },
  {
    version: "0.23.1",
    date: "2026-11-13",
    changes: [
      "Windows: deploy\\restart-operator-service.ps1 restarts the operator after an update. It stops an old operator still holding port 8020 (which kept serving old code), checks the new version answers, and refuses while a print, macro, homing, recording or the heater is active.",
      "Windows: a scanner is no longer listed as a camera (it had been made the science camera), and each camera's number now follows DirectShow's order, so a camera assigned to a role is the one that opens.",
    ],
  },
  {
    version: "0.23.0",
    date: "2026-10-27",
    changes: [
      "Calibrate → Auto can run on the certified chessboard (DEvision Q18-100-4.5). The plate is the length reference and fills the photo; the recoater encoder becomes the check. Photos whose corners cannot be numbered safely are dropped and listed.",
    ],
  },
  {
    version: "0.22.1",
    date: "2026-10-27",
    changes: [
      "Validate no longer scores a bad corner detection: a chessboard grid with uneven spacing is retried and never scored (it had produced a 24 mm \"failure\" on a good photo).",
      "Settings → Calibrations no longer lists the newest validation twice.",
    ],
  },
  {
    version: "0.22.0",
    date: "2026-10-26",
    changes: [
      "Settings → Calibrations: every saved science-camera calibration with its photos, run report, self-check and validations, viewable any time; \"use this calibration\" restores an older one.",
      "Validations now also keep the certified plate's photo as taken (unmarked), linked from Validate and kept under Calibrations.",
    ],
  },
  {
    version: "0.21.0",
    date: "2026-10-26",
    changes: [
      "Each calibration run is fitted three ways (all points; outliers over 3 px dropped; chessboard corners only) and keeps the one with the lowest error on held-out photos. The run report shows all three.",
      "New board preset: frame — 10×7, 12 mm squares, sized to fill the zoomed view in one placement.",
    ],
  },
  {
    version: "0.20.0",
    date: "2026-10-26",
    changes: [
      "Calibrate with several board placements: after a sweep, \"add a board placement\", move the board to an uncovered part of the bed and sweep again. The lens is then measured across the frame instead of extrapolated.",
    ],
  },
  {
    version: "0.19.3",
    date: "2026-10-26",
    changes: [
      "Calibration is corrected to the recoater encoder's millimetres: the engraved ChArUco board is ~0.2% small, which made certified validation fail. Recalibrate to get it.",
      "Validate shows the chessboard photo with every corner's error (colour + arrow), how much of the error is scale, and keeps every validation.",
      "Validate no longer says \"No calibration loaded yet\" when one is saved.",
    ],
  },
  {
    version: "0.19.1",
    date: "2026-10-21",
    changes: [
      "Opening the operator's own address (localhost:8020) no longer shows an old console; it explains why and opens this one.",
    ],
  },
  {
    version: "0.19.0",
    date: "2026-10-21",
    changes: [
      "Calibration run report shows each point's lens-fit residual as an arrow (direction and size), also drawn on the capture-pose photo.",
      "New board preset \"fine — 12×12, 5 mm\" for 20 MP stills: 121 chessboard corners instead of 9, fits the cylinder cut.",
      "The last calibration sweep's photos are kept on this computer, and the Calibrate page can compare three detection methods on them.",
    ],
  },
  {
    version: "0.18.0",
    date: "2026-10-21",
    changes: [
      "Calibrate shows a live camera view with the identified board points drawn on it, and each sweep photo with its points and the area covered so far.",
      "After the solve: the capture-pose photo with the board's edges where the new calibration predicts them, and the same photo corrected onto the bed.",
    ],
  },
  {
    version: "0.17.0",
    date: "2026-10-21",
    changes: [
      "Calibrate shows a full run report: every check against its limit, where the lens error sits, the photo coverage map, the calibrated area on the bed, and each photo. It survives a reload.",
      "The report compares the new run with the calibration in use and says plainly whether it is better, worse, or for a different photo size.",
      "A run that stops early keeps its photos and can be solved from them (5 or more with the board found).",
    ],
  },
  {
    version: "0.16.2",
    date: "2026-10-21",
    changes: [
      "Automatic calibration no longer stops at random positions (often the first). It counted one cached position reading three times as \"stopped\" and gave up mid-move.",
    ],
  },
  {
    version: "0.16.1",
    date: "2026-10-21",
    changes: [
      "Pick the calibration board on the Calibrate page itself; your choice is remembered. Opening the Calibration board page no longer resets it.",
      "Full-resolution calibration no longer fails on a pixel limit: the lens fit is judged in mm on the bed (limit 0.05 mm), and the result shows where the error is.",
    ],
  },
  {
    version: "0.16.0",
    date: "2026-10-21",
    changes: [
      "Calibration self-check before Save: move the board, take one photo, and the new calibration is checked against the board's true point distances. Save opens only when it passes.",
      "Validate works with the certified chessboard running off the photo. Only corners inside the calibrated area are scored, and the result says how many were used.",
      "When Validate fails, it now shows the reason instead of just \"400\".",
    ],
  },
  {
    version: "0.15.0",
    date: "2026-10-21",
    changes: [
      "Automatic calibration now uses the whole ChArUco board (the marker corners as well as the chessboard corners), so the calibrated area roughly doubles across the recoater.",
      "Every science still (prints, calibration and validation) is taken at the resolution in Camera settings. Recalibrate if that resolution is not 1920x1080.",
    ],
  },
  {
    version: "0.14.1",
    date: "2026-10-21",
    changes: [
      "Automatic calibration (and the camera-centring sweep) now waits until the recoater has really stopped before each photo; it used to photograph mid-move, so runs failed at the capture pose.",
    ],
  },
  {
    version: "0.14.0",
    date: "2026-10-20",
    changes: [
      "One-button science-camera calibration: place the board, press Start, confirm the planned recoater positions and watch; the camera sweeps the board inside your safety window, and only a passing run can be saved.",
      "The manual calibration can now finish: coverage counts where board corners land, not the board centre (manual mode is under Advanced).",
    ],
  },
  {
    version: "0.13.4",
    date: "2026-10-20",
    changes: [
      "A calibration is only applied to science stills of the size it was fitted on; other sizes are stored but not measured, with the reason recorded.",
      "Calibrate and Validate take their photo the same way print stills are taken (full resolution in lightweight mode), and warn when the camera resolution no longer matches the calibration.",
    ],
  },
  {
    version: "0.13.3",
    date: "2026-10-20",
    changes: [
      "Calibration boards can be cut square (to sit on the aluminium substrate) or round (to drop into the build cylinder); the small board defaults to a 98.5 mm circle for the ~99.2 mm bore.",
    ],
  },
  {
    version: "0.13.2",
    date: "2026-10-20",
    changes: [
      "Calibration boards engrave as solid shapes: each black area is one filled shape instead of one rectangle per marker bit, the DXF gets solid fills, and SVG is marked as the recommended laser format.",
      "Calibration boards carry a caliper scale bar (100 mm, or 50 mm on the small board) so the engraved size can be checked.",
    ],
  },
  {
    version: "0.13.1",
    date: "2026-09-23",
    changes: [
      "The Mac's hidden Recovery volume is no longer offered as an offload drive; only real external drives are listed.",
    ],
  },
  {
    version: "0.13.0",
    date: "2026-09-23",
    changes: [
      "Lightweight camera mode (Settings → Camera settings, on by default on Windows): live views at 1280×720 @ 15 fps, and every science still taken at full resolution, lossless, with that camera alone — the other views pause for a moment. For cameras that share a slow USB path.",
      "Camera views reconnect by themselves when a stream drops, with a visible message.",
      "The print now waits at each capture pose until that science still is stored (up to 10 s, then it continues and records the miss). Prints without a capturing camera are never held.",
    ],
  },
  {
    version: "0.12.1",
    date: "2026-09-23",
    changes: [
      "Truncated camera frames (the bottom never arrived over USB — a green band) are refused instead of being saved as science captures; the browser tries its next grab.",
      "Capture failures now say why: each browser attempt's reason and the operator fallback's answer, not only a 503.",
      "Camera fps limits follow the camera's real modes, with a warning when an uncompressed mode needs more USB bandwidth than a shared hub carries.",
      "Timeline, step and event-log numbers no longer show floating-point noise.",
      "Clicking the console ≠ operator badge explains the mismatch and gives the update command for the operator's OS.",
    ],
  },
  {
    version: "0.12.0",
    date: "2026-09-23",
    changes: [
      "Camera controls on the Mac: the operator reads and sets the camera's own controls (exposure, gain, brightness, white balance, focus and more) with their real ranges and factory defaults — the Mac browser exposes none of them.",
      "Reset camera settings to default: clears saved capture settings and sliders, returns browser controls to auto and, on the Mac, restores the camera's factory settings.",
      "Configure → Prime → Start: a primed bed belongs to the plan it was primed for and is used up by a print; START is blocked until primed and asks before printing on a bed primed for a different plan.",
      "Priming page redesign: numbered move rows with inline targets on every step, a pinned powder bar and status line, pinned Back/Next.",
      "Fixed: a priming move run right after typing a new target could use the old target.",
    ],
  },
  {
    version: "0.11.1",
    date: "2026-09-23",
    changes: [
      "Powder budget: START checks the powder in the feed against what the print needs. A short feed is refused with where it would stop; an unhomed feed needs confirmation; starting anyway stops safely when the powder runs out. The Print tab shows a live powder line.",
      "Priming: the 'paired to job' fill depth now counts the print's feed (not the build thickness) plus the thick precoats' feed — the old amount under-filled by about half.",
    ],
  },
  {
    version: "0.11.0",
    date: "2026-09-23",
    changes: [
      "Data offload: copy or MOVE runs to an external drive with hash verification (read-only disk images are hidden). Runs stay visible and viewable in Runs whether they live on this computer or a drive, can be restored back to local, and Reveal on disk works for drive runs.",
      "Storage: science stills are no longer saved twice when the camera is uncalibrated (~36% smaller runs; existing runs can be cleaned with the dedup tool), and overview timelapse frames are lighter.",
      "Printing: opt-in absolute layer seat stops build-height error from accumulating; the timeline follows the running step with a clear 'now' readout; shorter default dwells and tunable print pacing.",
      "Pistons: in-app backlash calibration with live plots, a re-measure check, a stable recommendation and saved history; per-cylinder max travel and a guard against builds beyond usable travel.",
      "Cameras & calibration: coverage-gated science-camera calibration with independent scale validation, calibration through the browser camera, an automatic camera-center sweep for the capture pose, and ignoring unwanted cameras.",
      "Windows: a 'Grant camera access' button, the real reason when a camera can't open, and camera names on Windows.",
      "Cameras: ignored cameras (like the built-in FaceTime camera) are hidden everywhere; the Settings tab is now 'Camera inventory'. ChArUco: large custom boards no longer overload the operator, and a preset board carries its parameters straight into calibration with the mm/px and bed-extent fields explained.",
      "Interface: alerts float over the page instead of pushing it down, archived jobs get their own section, a 5 mm jog step, numbers without floating-point noise, and the status bar shows the operator's exact commit so updates are visible.",
      "Analysis: exportable publication-style plots for backlash, layer accuracy, validation and sweeps.",
    ],
  },
  {
    version: "0.10.4",
    date: "2026-09-20",
    changes: [
      "ChArUco calibration board now includes a red CUT-layer outline so the laser cuts the board free from the stock (toggle it off for pre-cut pieces); every shipped preset is verified detectable by the OpenCV ChArUco detector.",
    ],
  },
  {
    version: "0.10.3",
    date: "2026-09-18",
    changes: [
      "Pre-jet, post-jet, and post-heat science stills now stop at the commissioned camera pose, settle, and hold until the browser finishes the exposure.",
      "Overview timelapse playback now assembles bounded previews instead of retaining every 4K frame in memory; original captured frames remain untouched.",
      "The overview timelapse switch and interval now live with the other run settings on the Print page.",
    ],
  },
  {
    version: "0.10.2",
    date: "2026-09-18",
    changes: [
      "Science captures now stay bound to the exact USB camera selected in the browser; unsafe macOS index fallback can no longer wake an iPhone Continuity Camera.",
      "Blank and near-uniform camera frames are rejected instead of being saved as successful layer captures.",
      "Camera permission checks no longer open an unspecified camera, and capture streams use bandwidth-safe previews before requesting a full-resolution still.",
    ],
  },
  {
    version: "0.10.1",
    date: "2026-09-18",
    changes: [
      "Science layer captures now fall back to the operator when the browser camera opens without delivering a usable frame.",
      "Camera Studio and Setup verify playable video and use bandwidth-safe previews without changing saved science-capture settings.",
      "The dock live-feed selection no longer overwrites overview/science camera assignments or duplicates the science feed in Camera Studio.",
    ],
  },
  {
    version: "0.10.0",
    date: "2026-09-18",
    changes: [
      "Controls page: axes laid out as a 2×2 board — printhead / recoater on top, feed / build piston below.",
      "Camera Studio enlarged to show both feeds much larger; its snapshot is now a lossless frame grab.",
      "Camera Settings restored: per-camera pixel format (YUY2 = uncompressed/lossless, or MJPG), resolution, fps, and exposure, with the camera model shown.",
      "Science stills captured losslessly for layerwise CAD comparison; a unique-id-bound server capture path keeps the correct camera shooting.",
      "Timelapse from the overview (streaming) camera, in addition to the science camera.",
      "Archive a completed print from the Jobs page; a note explains the RIP's automatic _archive copy.",
      "Jobs and Runs resolve to the real hot-folder data durably across reinstalls; a loud banner warns when a fallback path is in use.",
      "Print-parameter explainers now pop up instantly as a styled tooltip (no slow native hover bubble).",
    ],
  },
  {
    version: "0.9.0",
    date: "2026-09-17",
    changes: [
      "Live feed panel renamed and de-cluttered; camera selector kept.",
      "Per-stage capture selection (pre-jet / post-jet / post-heat) and a stage filter on Runs stills.",
      "Client-side science-camera capture — the assigned science camera is always the one that shoots.",
      "Removed dry-run mode; a print now guides you to prime the bed before starting.",
      "ChArUco board: custom sizes and a live (non-saved) preview.",
      "Hover tooltips on every print parameter; STOP + reference-at-current share a row; 'go to' no longer clips.",
      "This changelog — click the version in the status bar to see console history.",
    ],
  },
  {
    version: "0.8.6",
    date: "2026-09-16",
    changes: [
      "Lossless WebP capture storage with per-layer CAD-slice alignment.",
      "Per-camera settings (resolution / fps / exposure), including the science camera's high-res modes.",
      "Job vs Print split: Job queues; Print configures and starts.",
      "Timeline-jump no longer reports a false first-layer accuracy error.",
    ],
  },
];

/** The newest changelog version — should equal the baked __APP_VERSION__ (kept in sync by hand). */
export const CHANGELOG_VERSION: string = CHANGELOG[0]?.version ?? "0.0.0";
