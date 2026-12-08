# Meteor Remote API integration — design

Status: **built and simulator-tested; not yet run on hardware.** 2026-12-08. Foundation (§3),
print-loop wiring (§7) and the Meteor control page (§7b) are in. Bench gates (§6) are still open.

Supersedes the "deferred" items in `2026-09-16-meteor-adapter-design.md`: the PCMD_* control DLL
is no longer needed. Feeds the open questions in `2026-11-13-per-layer-jet-pages-design.md`
("the console has no handshake with Meteor", "a missed trigger shifts every later page").

## 1. What the Meteor Remote API is (verified)

Source: `C:\Program Files\Meteor Inkjet\Meteor\Doc\MeteorRemoteApi.chm` (Meteor 4.8.33560.42),
the bundled `Samples\MeteorRemoteApiSamples_*.zip`, `Doc\TechnicalNotes.zip`, and a live
read-only session against MetIndustrial on the controller PC.

- **Transport:** bare UTF-8 JSON objects over TCP. No framing; several objects can arrive in one
  `recv()`. **Uplink** (we request, Meteor acks) is port **5555**. **Downlink** (Meteor pushes
  events, we ack) is port **5556**. Every request has `cmd` and an integer `sn`, and the Ack echoes
  the `sn` with a string `result`.
- **Enabled already.** The active PrintEngine config is
  `C:\Users\Public\Documents\Meteor\Config\PccE\Test-Xaar-2002.cfg`. It has
  `TcpCommandServerEnabled = 1` and `TcpCommandServerPrintEngineErrorEvents = 1`.
- **The running app is MetIndustrial**, listening on `0.0.0.0:5555/5556`. Its `QueryApiReq` lists
  23 uplink commands. Downlink events are `JobStateChanged` and `PrintEngineError`.
- **Live readings:** print mode `NEW`, empty queue, head temperature `0.0` (heads unpowered at the
  time), encoder `scanningabsxcount = -1`. `GetHdcSerialNumber` returns `headsupported: false` on
  this HDC.

| Need | Command |
|---|---|
| Queue a sliced build | `AddPrintJobReq` (`filename` = hot-folder name **or full path on the controller PC**, `firstpage`/`lastpage`, `repeatnum`, `xoffset`/`yoffset`, `priorityprint`) |
| Start / stop / pause / delete | `OperateJobReq` (`operate`, optional `bidirectional`, `firstscanforwards`) |
| Per-page handshake | `PrintJobSingleStateReq` → `Pending / BufferedToHardware / ReadyToPrint / StartedPrinting / Printed` |
| Job / queue state | `PrintJobStateReq`, `CurrentPrintJobStateReq` (adds `inkEst` in nL per page), `JobQueueStateReq` |
| Swath detail (MetIndustrial) | `MetIndustrialSwathDetailsReq` (per swath: loaded, printed, start px, Y position, direction) |
| Encoder / PD | `FireFrequencyReq` → fire frequency, `pdcount`, `scanningabsxcount` (encoder px) |
| Head temperature | `HeadTemperatureReq` (pcc, hdc, head) → 1/10 °C |
| **Any PrintEngine signal** | `SetSignalReq` = `PiSetAndValidateSignal`: **`SIG_SPIT`**, `SIG_FORCEPD`, `SIG_FORCEWHITE`, `SIG_ENABLETICKLE`, `SIG_SET_TICKLE_FREQ`, `SIG_OUTx` GPIO, `SIG_HDPOWER`, `SIG_HDPWR_SET_WDT`, `SIG_PDSKIP`, `SIG_SKIP_DOC`, … |
| Calibration (live) | `GetCalibrationReq` / `UpdateCalibrationReq`: `MissingNozzles`, `HeadVoltages`, `HeadPositions`, `PlanePositions`, `ImagePositions`, `ColourBalances`, `StitchBalance/Adjust` |
| Print modes | `Define/Select/Remove/GetPrintModeReq` (XDpi, BitsPerPixel, CopiesPerPcc) |

**Spitting.** `SIG_SPIT` fires every nozzle `state` times (1–65535) at `TickleFreqHz`, which is
9000 Hz in our config. pcc=0 and hdc=0 means all configured heads. `xaddr` selects the waveform:
0 = the current printing waveform, 255 = reload it, 1–100 = a temporary spit waveform. Spit
waveforms are **Xaar only — that's us** — and the temporary-waveform form is not allowed during a
print job. Example: 500 spits take 500 / 9000 ≈ 56 ms.

## 2. Architecture and deployment

```
 personal laptop / Mac                    controller PC (Windows, this machine)
 ─────────────────────                    ────────────────────────────────────────────────
 browser: hosted UI ─┐                    vpi-serve (FastAPI :8020)  ← the only thing that talks
 vpi-meteor CLI ─────┼── tunnel ────────▶    ├─ MachineMotion 2  (HTTP :8000 / MQTT :1883, LAN)
                     │  (SSH -L or            ├─ MeteorClient → localhost:5555/5556 (MetIndustrial)
                     │   Tailscale)           └─ jobs: Dropbox "Hot Folder" (local paths)
                                           MetIndustrial / MetPrint → PrintEngine → PCC2E ("Ethernet 5")
```

- **The operator backend stays on the controller PC.** It is the only machine with all of the
  following: the MachineMotion LAN, the Meteor server on localhost, and the job files at the local
  paths that `AddPrintJobReq` needs. Meteor resolves `filename` on *its own* disk.
- **Other computers are thin clients.** They use the hosted UI, or the CLI, through an
  authenticated tunnel to the controller PC's :8020 (and :5555 if the CLI should talk to Meteor
  directly). Sliced jobs already arrive through Dropbox. `job.complete` is checked on the
  controller PC, so a half-synced job reads as NOT ready.
- **`meteor_remote` is stdlib-only.** The same code runs as `python -m
  vention_printer_interface.meteor_remote --host <pc>` on Windows or macOS.
- **One owner.** Route all Meteor traffic through the operator, so `sn` handling, downlink acks
  and the fault latch live in one process. Downlink delivery pauses until each event is acked, so
  two clients fighting over :5556 would lose events.

### Security (action needed)

The Remote API has **no authentication**. Windows Firewall currently allows inbound connections
to `MetIndustrial.exe` on the **Domain and Public** profiles, and to `MetPrint.exe` on **Any**
profile. The campus NIC (`Ethernet`, 143.215.x.x) is on the Domain profile. So anything on the
campus network that can reach this PC could, for example, queue jobs, spit, cut head power or shut
the app down. Recommended fix:

1. Restrict those four rules' `RemoteAddress` to `LocalSubnet` (or `127.0.0.1` plus the lab
   subnet), or disable them on the Domain/Public profiles.
2. Reach the PC remotely only over SSH (`ssh -L 8020:localhost:8020 -L 5555:localhost:5555
   user@controller`) or Tailscale.

## 3. Built in this change

- `backend/vention_printer_interface/meteor_remote/`
  - `protocol.py`: enums, `Sig`, and `signal_id()` packing.
  - `client.py`: `MeteorClient`. Features:
    - thread-safe uplink with `sn` matching and a stream JSON decoder
    - downlink listener that auto-acks, records job events and errors, and calls callbacks
    - one reconnect for idempotent queries only; job-mutating commands are never resent
    - typed helpers for every command, including `spit`, `force_pd`, `force_white`, GPIO,
      tickle, power watchdog, calibration and print modes
  - `spit.py`: `SpitPolicy` and `SpitScheduler` (§4).
  - `__main__.py`: CLI (`api`, `status`, `spit`, `tickle`, `add`, `start/stop/pause/unpause`,
    `delete`, `job`, `doc`, `wait`, `signal`, `calibration`, `listen`, `raw`).
- `backend/vention_printer_interface/control/meteor_remote_adapter.py`: `RemoteApiMeteorAdapter`.
  It satisfies the existing `MeteorAdapter` protocol and adds `arm`, `confirm_layer`,
  `spit_if_due` and `telemetry`.
- `backend/tests/test_meteor_remote.py`: 8 tests against a fake MetPrint TCP server. The fake
  splits replies across writes and glues events together. The tests cover `sn` matching, error
  results, `SIG_SPIT` packing, downlink acks, `wait_job`, scheduler policy and interlock, and the
  adapter arm → trigger → confirm → missed-layer → end sequence.
- Verified on this PC: QueryApi, status (temperature, encoder, queue, current job, mode) and HDC
  serial against the live MetIndustrial. **Nothing that fires, moves or queues was sent.**

## 4. Position-based spitting

MetPrint/MetIndustrial auto-spit (`AutoSpitSeconds = 2`, `AutoSpitCount = 500`, currently off) is
time-only and blind to the carriage. In the new design the operator owns the decision:

- **When.** `SpitPolicy` makes a spit *due* on any of these: before the first pass of a build;
  every N printing layers; time since last fire ≥ `max_idle_s` (recoat plus heater sweep can be
  tens of seconds); printhead travel since last spit ≥ `max_travel_mm`.
- **Where (interlock).** `SpitScheduler.spit_now` reads the printhead axis position from the
  `Controller` poll and **refuses**, with `SpitInterlockError`, unless the head is within
  `position_tolerance_mm` of `spittoon_mm`. A bug can at worst skip a spit. It can never put
  binder on the bed.
- **Choreography.** This replaces the purge dwell at print_settings.py:660-670. When a spit is
  due, the steps become:

  `move_abs PRINTHEAD spittoon_mm` → `wait` → **`meteor_spit`** (blocking; the spit call returns
  after the PrintEngine accepts it) → `dwell count/freq + margin` → continue to the jet pass.

  `purge_mode` / `purge_every_n_layers` map onto `SpitPolicy.every_n_layers`. Idle and travel
  triggers are evaluated at run time, not compile time, so `compile_print` emits a *candidate*
  `meteor_spit` before each pass, and `PrintController._issue` skips it when `due()` is None.
- **Hardware alternative.** `HeadSpitIn = <GPIO>` in the `[Xaar200X]` cfg section spits on a PCC
  GP input. A MachineMotion digital output could drive it directly. Meteor support must confirm
  it works for Xaar 2002. Keep it as a fallback; the API path needs no wiring.

## 5. Triggering and the per-layer handshake

- **Software PD removes the open hardware question.** The 09-16 spec deferred the trigger because
  it needed a free MachineMotion output wired to the Meteor PD input. `SIG_FORCEPD` over the API
  does the same with no wiring. Timing stays deterministic if the PD is forced while the carriage
  is **still parked**: printing starts `ProductDetect.Xoffset` *encoder* pixels after the PD, so
  TCP latency (tens of ms) shifts nothing. Set `RemoteApiMeteorAdapter(trigger="force_pd")`.
- **Handshake.** After each pass's `wait`, a `meteor_confirm` step polls
  `PrintJobSingleStateReq(doc = layer − 1)` until it reads `Printed`. Otherwise it latches a fault
  and holds the next recoat. This replaces "a missed trigger shifts every later page" with "the
  build stops on the layer where it happened".
- **Fault latch.** A `PrintEngineError` downlink event should go through the same fault path as
  an MM fault, via `client.on_event`.

## 6. Bench gates (in order, on hardware)

1. **Gate A — paper, no binder.** Run `add` with the full path to `<job>_Page1_Clr1.tif`, plus
   `--first 1 --last N`. Confirm that MetIndustrial queues the whole page group and that
   `doc <id> 0..N-1` walks the pages in order.
2. **Gate B — spit over the spittoon.** Run `spit --count 50`, first with the job idle, then with
   the job started and waiting for a PD. Confirm the job still prints page 1 afterwards. This
   tests the assumption that a waveform-0 spit is legal mid-job.
3. **Gate C.** Force PD with the carriage parked, then move. Measure image start against the
   `ProductDetect.Xoffset` prediction over 10 passes.
4. **Gate D.** Skip a trigger on purpose. `confirm_layer` must raise and the operator must latch
   a fault.
5. **Gate E.** Head temperature reads non-zero once the heads are powered, which sets
   `temp_range_c`.

Also resolve the mode question: the running app is **MetIndustrial** with
`Scanning = 1 / UseSinglePassScanning = 1`. The 11-13 recon notes `1-GT-Xaar2002.cfg` with
`Scanning = 0`. Decide which app and cfg is canonical for builds before Gate A.

## 7. Print-loop wiring (built)

Implemented as planned below, with these specifics:
- `PrintSettings`: `meteor_control` (off by default: plans compile byte-for-byte as before),
  `meteor_trigger` (`external` | `force_pd`), `spit_count`, `spit_settle_s`,
  `meteor_confirm_timeout_s`. Validation refuses `meteor_control` with `n_jet_passes != 1`.
- The spit schedule IS the purge schedule (`purge_mode` / `purge_every_n_layers`); the purge
  position is the spittoon. `compile_print` emits `meteor_arm` (setup), `meteor_spit` + `spit
  settle` dwell (purge window), `meteor_trigger` (before the outbound pass), `meteor_confirm`
  (after its wait), `meteor_end` (finish, and on the feed-exhausted stop). TS mirror updated and
  now honours `purge_position_mm` (it had silently used `printhead_start_mm`).
- `PrintController` runs Meteor steps on a single `meteor-step` worker thread and holds them in
  flight like a `wait`: the poll thread (telemetry, e-stop) never blocks on the network. A failure
  or timeout FAULTs the print; abort / fault calls `MeteorService.abort` (stop + delete) off-thread.
  A Meteor-control plan refuses to start if the operator has no Meteor connection.
- `control/meteor_service.py` (`MeteorService`) owns the connection and the single spit
  interlock: printhead position known, stationary, and within 2 mm of the spittoon.
- Manual spit (`POST /api/meteor/spit`): idle → spit now (or park + spit); print RUNNING → needs
  `confirm_during_print`, then is QUEUED and fires at the next spittoon stop (merged into a
  scheduled spit, or at the next trigger if the head is parked there); PAUSED → needs
  confirmation, spits now if interlocked. A non-Meteor print can't queue (no safe window).
- `vpi-serve --meteor-host localhost [--meteor-cfg PATH]` (or `$VPI_METEOR_HOST`) enables it.

### 7b. Meteor control page (built)

New **meteor** tab (`frontend/src/components/views/MeteorView.tsx`, API in
`api/meteor_routes.py`):
- Status: connection, app + pid, event channel, head temperature, encoder, print mode, queue,
  current job, recent PrintEngine errors; restart / launch MetIndustrial (local only; restart uses
  `ShutdownReq`, which Meteor refuses while a job is active).
- Nozzles: the guarded Spit button (also on the Print tab), idle tickle on/off, spit/tickle
  frequency (live), recent spits, per-layer page confirmations.
- Head, trigger & queue: heads on/off, test trigger (SIG_FORCEPD), queue start/pause/unpause/stop
  and delete. During a print, power/trigger/start/delete are locked; pause/stop need confirmation.
- Head voltages (live, `UpdateCalibrationReq`): labelled per-entry editor. Xaar 2002 reports
  `Vhead,rowA..D adj,+3 spare` (live: `26.0,0.8,1.1,1.8,1.6,0,0,0`).
- Missing nozzles (live): per-plane head:nozzle chips.
- Waveforms & config (restart required): waveform slots, per-HDC waveform + base voltage
  (15–30 V for Xaar200X), add a slot from the waveform library, `ForceImmediateVoltageUpdate`.
  Edits are whitelisted, line-preserving, and backed up to `<cfg>.vpi-<timestamp>.bak` first.
- Positions & balance: read-only for now.

## 7a. Original wiring plan

1. Add `SpitSettings` (policy fields plus `spittoon_mm`) and `meteor_trigger` to `PrintSettings`.
2. `compile_print` emits `meteor_arm` (setup), `meteor_spit` (candidate, per pass),
   `meteor_trigger` (before the outbound move), `meteor_confirm` (after the pass `wait`) and
   `meteor_end` (finish). Mirror the change in `frontend/src/lib/print_settings.ts`, which the
   parity tests require.
3. `PrintController._issue` dispatches these to the adapter. Add `meteor_confirm` to the blocking
   kinds in `_advance`, and add a non-blocking `meteor_confirm` gate polled in `tick()`, modelled
   on `await_capture`.
4. `api/app.py`:
   - choose the adapter with `--meteor remote|hot_folder|sim`
   - add `GET /api/meteor/telemetry` and `POST /api/meteor/spit` (for manual priming, interlocked)
   - add a Meteor panel in the UI showing temperature, queue, last spit and the confirm trail
5. The recorder logs every spit, confirm, temperature and `inkEst` into the run record.

## 8. Other features the API makes possible (ranked by value / effort)

1. **Per-layer verification log.** Record page `Printed` time, encoder px and `inkEst` (nL) per
   layer. This gives measured binder delivered per layer for saturation studies. *Low effort.*
2. **Head-temperature gating and logging.** Hold the build start until the head is within band,
   and log temperature per layer alongside the IR-heater data. *Low.*
3. **Head-power watchdog.** Send `SIG_HDPWR_SET_WDT` from the operator heartbeat, so that if the
   operator dies the heads power off rather than sitting idle and drying. *Low.*
4. **Idle tickle control.** Turn on `SIG_ENABLETICKLE` during long recoat/heat phases and off
   while printing. Tune `SIG_SET_TICKLE_FREQ`. *Low.*
5. **Closed-loop nozzle health.** Print a nozzle-check page onto a witness strip, image it with
   the existing `vision/` science cams, detect missing jets, then push
   `UpdateCalibrationReq{MissingNozzles}`. Meteor compensates with neighbouring nozzles. Only
   on-the-fly with hot reload or FIFO, and it returns `CommandUnavailable` while the Setup window
   is open. *Medium.*
6. **Per-layer drop-volume (FGM).** Change `HeadVoltages` per layer through
   `UpdateCalibrationReq`. Needs `[Application] ForceImmediateVoltageUpdate = 1` for on-the-fly
   reload. Use it to grade binder saturation through the build without re-slicing. *Medium; needs
   a drop-mass calibration curve.*
7. **Selective blanking.** `SIG_FORCEWHITE` masks the head (or rows via `xaddr`) mid-job, e.g.
   for edge-guard layers or isolating a bad row. *Low.*
8. **Registration trim.** Shift a layer with no re-RIP: `xoffset`/`yoffset` per job, or live
   `ImagePositions`/`HeadPositions`. Pairs with the Lane-A dimensional-compensation work. *Low.*
9. **Encoder cross-check.** Compare `FireFrequencyReq.scanningabsxcount` with the MachineMotion
   position to detect encoder slip or a disconnected encoder before a pass. *Low.*
10. **GPIO.**
    - `SIG_OUTx` drives auxiliary devices on Meteor's clock.
    - `EnablePrintClockIn` (cfg) wires the e-stop chain to stop jetting in hardware.
    - `DocsQueuedLane1Out` / `InImageOut` (cfg) give the MachineMotion a hardware "Meteor ready"
      / "printing now" input.

    *Medium (wiring).*
11. **Job provenance.** Store `GetCalibrationReq`, print mode and the HDC serial in every run
    record. *Low.*
