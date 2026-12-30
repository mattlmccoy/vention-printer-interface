/** REST client. Every state-changing call carries X-VPI-Client: 1 (the operator's cross-origin
 *  guard). Method + path per call are locked by api.test.ts so a Save can never silently 405. */

import type { NozzleCheckResult } from "./nozzle_check.ts";
import type { GeometryBody, PlacementStatus } from "./placement.ts";
import type { EncoderCalibration, EncoderLive, EncoderReport, SweepPlanInfo, SweepSnapshot, SweepStatus } from "./encoder.ts";
import type { MeteorOutputs, OutputRule } from "./outputs.ts";
import type { NozzleUsage } from "./nozzle_coverage.ts";
import type { DiffScores } from "./diff_map.ts";
import type { PrintCheckReport, PrintCheckSummary } from "./print_check.ts";
import type { UsbHealth } from "./usb_health.ts";
import type { RelayInfo } from "./update.ts";
import type { IdsBridgeStatus, IdsCommandResult } from "./ids_link.ts";
import { apiUrl, loadOperatorBase } from "./operator.ts";
import type { CalibrationDetail, CalibrationSummary } from "./calibration_history.ts";
import type { ResidualGroup, SelfCheckResult } from "./autocal.ts";
import type { LastSweep } from "../components/CalibrationRunReport.tsx";
import type { StatusPayload } from "./telemetry.ts";

export const SITE_MODE = import.meta.env?.VITE_SITE_MODE === "1";
export const CLIENT_HEADER = "X-VPI-Client";
let base = loadOperatorBase(typeof localStorage === "undefined" ? null : localStorage, { siteMode: SITE_MODE });
export function operatorBase(): string { return base; }
export function setOperatorBase(b: string): void { base = b; }

export class ApiError extends Error {
  status: number;
  /** FastAPI's raw `detail` (a string, or an object such as the overclock refusal). */
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

/** A remote-access session ended (expired, or the passcode changed): go back to the login page. */
export function needsRemoteLogin(status: number, detail: string): boolean {
  return status === 401 && detail.startsWith("remote access:");
}
export function remoteLoginUrl(here: string): string {
  return `/remote-login?next=${encodeURIComponent(here || "/")}`;
}

/** Remote access (Settings › Remote access): the lab PC's Cloudflare tunnel and its passcode. */
export type RemoteStatus = {
  state: "stopped" | "starting" | "running" | "error";
  url: string | null;
  error: string | null;
  started_at: number | null;
  log: string[];
  has_passcode: boolean;
  autostart: boolean;
  link_file: string;
  link_error: string | null;
  cloudflared: string | null;
  install_hint: string | null;
  via_tunnel: boolean;
};

/** FastAPI `detail` as text (objects such as the overclock refusal carry a `message`). */
export function detailText(raw: unknown): string {
  if (raw && typeof raw === "object") {
    const m = (raw as { message?: unknown }).message;
    return typeof m === "string" ? m : JSON.stringify(raw);
  }
  return String(raw);
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (method !== "GET" && method !== "HEAD") headers[CLIENT_HEADER] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(apiUrl(base, path), { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await res.text();
  let data: unknown = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const raw = data && typeof data === "object" && "detail" in data ? (data as { detail: unknown }).detail : undefined;
    const detail = raw !== undefined ? detailText(raw) : text || res.statusText;
    if (needsRemoteLogin(res.status, detail) && typeof location !== "undefined") {
      location.assign(remoteLoginUrl(location.pathname + location.search));
    }
    throw new ApiError(res.status, `${res.status} ${detail}`, raw);
  }
  return data as T;
}

/** Like req() but returns the raw response body as a Blob — for binary downloads (seaborn PNG/PDF
 *  exports). Same client-header + FastAPI-detail error handling as req(). */
/** POST a photo as the raw body, keeping the operator's reason when it refuses. */
async function postPhoto<T>(path: string, blob: Blob): Promise<T> {
  const res = await fetch(apiUrl(base, path), {
    method: "POST",
    headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/png" },
    body: blob,
  });
  if (!res.ok) {
    const detail = await res.json().then((j: { detail?: string }) => j.detail).catch(() => undefined);
    throw new ApiError(res.status, detail ?? `${res.status} ${path}`);
  }
  return res.json() as Promise<T>;
}

async function reqBlob(method: string, path: string, body?: unknown): Promise<Blob> {
  const headers: Record<string, string> = {};
  if (method !== "GET" && method !== "HEAD") headers[CLIENT_HEADER] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(apiUrl(base, path), { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    let detail = text;
    try { const j = JSON.parse(text); if (j && typeof j === "object" && "detail" in j) detail = String((j as { detail: unknown }).detail); } catch { /* keep text */ }
    throw new ApiError(res.status, `${res.status} ${detail || res.statusText}`);
  }
  return res.blob();
}

/** Trigger a browser "save file" for a fetched blob (download-button glue). */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export interface PathsInfo {
  jobs_root: string; jobs_root_source: string; jobs_root_is_fallback: boolean;
  experiments_root: string; experiments_root_source: string; experiments_root_is_fallback: boolean;
  config_path: string;
}
export interface Health { version: string; build?: string | null; api_version: string; backend: string; platform: string; paths?: PathsInfo | null }
// Data offload — verified copy of runs to a picked external drive. See backend offload.py.
export interface Drive { name: string; path: string; total_bytes: number; free_bytes: number }
export interface OffloadPlanRow { run: string; at_dest: boolean }
export interface OffloadJob { state: "idle" | "running" | "done" | "cancelled" | "error"; mode?: "copy" | "move"; dest?: string; progress?: { runs_done: number; runs_total: number; current: string; file_done: number; file_total: number }; files_copied?: number; files_skipped?: number; errors?: string[] }
export interface TimingConfig { print_min_wait_s: number; print_poll_interval_s: number; defaults: { print_min_wait_s: number; print_poll_interval_s: number } }
export interface Discovery { candidates: Array<{ backend: string; ip: string | null; label?: string; reachable: boolean }>; connected: { backend: string } }
export interface MeteorStatus { backend: string; available: boolean; ready: boolean; job_name: string | null; layers_ready: number; layers_expected: number; detail: string; remote_api?: boolean;
  /** Head voltages saved in Meteor's cfg that drive an ASIC past the printhead's limit. */
  drive_warnings?: string[] }
// Meteor Remote API control page — see backend control/meteor_service.py + api/meteor_routes.py.
export interface MeteorSpitRec { t: number; layer: number | null; count: number; reason: string; position_mm: number }
export interface MeteorTelemetry {
  enabled: boolean; host?: string; local?: boolean; reachable?: boolean;
  app?: { name: string; exe: string | null; pid: number } | null;
  jobid?: string | null; downlink?: boolean; errors?: MeteorErrorMsg[];
  head_temp_c?: number | string; encoder?: { frequency?: number; pdcount?: number; scanningabsxcount?: number } | string;
  spittoon_mm?: number | null; printhead_mm?: number | null; at_spittoon?: boolean; pending_spit?: number | null;
  spits?: MeteorSpitRec[]; confirms?: Array<{ layer: number; state: string; waited_s: number }>; error?: string;
  clean?: MeteorClean | null; base_freq_hz?: number | null;
}
export interface MeteorErrorMsg { t: number; text: string; benign: boolean; count?: number }
export interface MeteorClean {
  state: "running" | "done" | "cancelled" | "failed"; duration_s: number; freq_hz: number; target: string;
  total: number; fired: number; started: number; ended?: number; error: string | null;
}
export interface MeteorSpitBody { confirm_overclock?: boolean; count: number; park?: boolean; confirm_during_print?: boolean; cancel?: boolean; pcc?: number; hdc?: number; freq_hz?: number | null; operator_confirms_position?: boolean; anywhere?: boolean }
export interface MeteorCleanBody { confirm_overclock?: boolean; duration_s: number; freq_hz: number; pcc?: number; hdc?: number; park?: boolean; confirm_during_print?: boolean; operator_confirms_position?: boolean; anywhere?: boolean }
export interface MeteorOverview {
  telemetry: MeteorTelemetry;
  api?: { uplinkcommands?: string[]; downlinkcommands?: string[]; error?: string };
  queue?: string[] | { error: string };
  current_job?: { jobId?: string; jobState?: string; printedNum?: number; fileName?: string; result?: string; error?: string };
  print_mode?: string | { error: string };
}
export interface WaveformSlot { slot: number; name: string; found: boolean; id: string | null; drop_class: number | null; levels: number | null; palette: number[] | null; sclk_ns: number | null; sclk_source: string | null; max_hz: number | null; subdrop_rate_hz: number | null; warnings: string[]; printing: boolean }
export interface WaveformLibrary { installed: number; names: string[]; no_slot: string[]; restart_required: boolean }
export interface WaveformReport { slots: WaveformSlot[]; print_slots: number[]; print_max_hz: number | null; head_drop_class: number | null; base_freq_hz: number | null; base_overclock: string | null; library?: WaveformLibrary | null; unblock_slot?: number | null }
export interface UnblockerBody { slot: number; freq_hz: number; burst_s: number; rest_s: number; bursts: number; voltage: number | null; ink_flowing: boolean }
export interface UnblockerStatus { state: "idle" | "running" | "done" | "stopped" | "aborted" | "failed"; program?: UnblockerBody; fires?: number; bursts_done?: number; reason?: string | null; restored?: boolean | null; restore_error?: string | null; pending_restore: boolean; temp_limit_c: number; phase?: string | null; waveform?: string | null }
export interface MeteorSpitResult { queued: boolean; fired: boolean; count?: number; position_mm?: number; detail?: string; cancelled?: boolean; reason?: string }
export type MeteorCalibration = Record<string, unknown>;
export interface MeteorHeadInfo { key: string; pcc: number; hdc: number; head: number; temp_c: number | null; serial: string | null; supported: boolean; error?: string }
export interface MeteorHealthEvent { t: number; kind: "error" | "temperature"; text: string; action: string; paused: boolean; extra: Record<string, unknown>; count?: number; first_t?: number | null }
export interface MeteorWatchdog { enabled: boolean; timeout_s: number; renew_every_s: number; armed: boolean; last_renewal: number | null; last_error: string | null; renewals: number }
export interface MeteorHealth {
  reachable: boolean | null; error: string | null; discovered: boolean; heads: MeteorHeadInfo[]; temp_period_s: number;
  history: Array<{ t: number; temps: Record<string, number> }>; events: MeteorHealthEvent[];
  rules: { pause_on_error: boolean; temp_limit_c: number | null }; watchdog: MeteorWatchdog; now: number;
}
export interface MeteorSwath { index: number; reverse: boolean; y_px: number | null; start_px: number | null; length_px: number | null; loaded: boolean; printed: boolean; state: "printed" | "loaded" | "waiting" }
export interface MeteorSwaths {
  jobid: string | null; job_state: string | null; file: string | null; printed: number | null;
  swaths: MeteorSwath[]; swaths_required: number | null; swath_result: string | null;
  encoder: { frequency_hz: number | null; pd_count: number | null; scan_x_px: number | null };
  events: Array<{ t: number; jobid: string; state: string }>; now: number;
}
export interface MeteorCfgWaveform { idx: number; path: string; name: string; exists: boolean }
/** Highest per-ASIC drive voltage (Vi + row offset + ASIC trim) vs the printhead's limit. */
export interface MeteorDrive { limit_v: number | null; max_vdd2: number | null; row: number | null; voffset: number; ptrim: number; max_head_voltage: number | null; over: boolean }
export interface MeteorCfgHdc { pcc: number; hdc: number; used: boolean; waveform_idx: number; waveform_explicit: boolean; head_voltage: number | null; drive?: MeteorDrive }
export interface MeteorCfg {
  path: string; modified: number; head_type: string; pcc_type: string | null; scanning: string | null;
  tickle_freq_hz: number | null; tickle_enabled: string | null; xdpi: number | null; bits_per_pixel: number | null;
  force_immediate_voltage_update: string | null; auto_spit: { active: string | null; seconds: number | null; count: number | null };
  plane_heads: string[]; waveforms: MeteorCfgWaveform[]; head_drivers: MeteorCfgHdc[]; voltage_range: [number, number];
  drive_limit_v?: number | null; drive_warnings?: string[];
  editable?: boolean; backup?: string; restart_required?: boolean;
}
export interface MeteorCfgEdit {
  head_drivers?: Array<{ pcc: number; hdc: number; waveform_idx?: number; head_voltage?: number }>;
  waveform_slots?: Record<string, string>; tickle_freq_hz?: number; force_immediate_voltage_update?: boolean;
}
/** Idle auto-spit (operator MeteorService.auto_spit_state). `waiting` says why it isn't spitting now. */
export interface MeteorAutoSpit { enabled: boolean; interval_s: number; count: number; waiting: string; last_spit_at: number | null }
export interface PrintSettingsPayload { plan: Record<string, unknown>; validation: string[]; n_steps: number; estimated_duration_s: number; min_wait_s: number; total_layers: number; total_thickness_mm: number; feed_demand_mm: number; bounds: Record<string, unknown>; limits: Record<string, unknown>; exposure: { energy_j: number; time_s: number; sweep_speed_mm_s: number } }
export interface AxisMotion { max_speed: number | null; max_accel: number | null; bounds: { max_speed: [number, number]; max_accel: [number, number] }; limit_speed: number; limit_accel: number }
/** GET /api/print/feed-budget (control/feed_budget.py). available/sufficient/layers_supported are null
 *  when the feed position can't be verified (not homed / no telemetry); unknown_reason says why. */
export interface FeedBudgetPayload { demand_mm: number; available_mm: number | null; layers_total: number; layers_supported: number | null; sufficient: boolean | null; unknown_reason: string | null; refills?: number | null }
/** One operator-side UVC control, read from the camera (GET /api/vision/uvc/{id}/controls). */
export interface UvcControl {
  key: string; label: string; kind: "range" | "bool" | "menu"; auto_key: string | null;
  value: number | boolean; default: number | boolean;
  min?: number; max?: number; step?: number; options?: { value: number; label: string }[];
}
export interface FlatFieldSummary { version: string; image_size: [number, number]; unevenness: number }
export interface UvcCamerasPayload { available: boolean; reason: string | null; cameras: import("./uvc_controls.ts").UvcCamera[] }
export interface UvcResetPayload { reset: string[]; failed: Record<string, string>; controls: UvcControl[] }
export interface PrimingPayload { settings: Record<string, number>; validation: string[]; n_steps: number; n_thick_precoats: number; limits: Record<string, unknown> }
export interface PrimedPayload {
  primed: { part_mm: number; feed_mm: number; captured_at: number; plan_fingerprint?: string | null; consumed_at?: number | null } | null;
  /** Is the captured bed ready for the CURRENT plan? Absent from operators older than 0.12. */
  status?: import("./print_flow.ts").PrimeStatus;
}
export interface BacklashPositionResult { ref_mm: number; backlash_median_mm: number; backlash_mag_median_mm: number; reps_mm: number[] }
export interface BacklashResult { axis: number; recommended_mm: number; cancelled: boolean; positions: BacklashPositionResult[] }
export interface BacklashSession { state: "idle" | "running" | "done" | "cancelled" | "error"; axis: number | null; progress: { done: number; total: number }; current_ref_mm: number | null; partial_positions?: BacklashPositionResult[]; result: BacklashResult | null; error: string | null }
// Persisted backlash cal history (survives restarts) — see backend control/backlash_history.py.
export interface BacklashHistoryItem { id: string; saved_utc: string; axis: number; recommended_mm: number | null; n_positions: number }
export interface BacklashRecord { id: string; saved_utc: string; axis: number; recommended_mm: number | null; positions: BacklashPositionResult[] }
export interface VisionStatus { cameras: string[]; calibration: string | null; calibration_image_size?: [number, number] | null; queue: { drops: number }; active: boolean; roles_resolved: boolean; unresolved: string[] }
export interface VisionCameraSpec { role: string; index: number; path: string | null; backend: number | null; width: number | null; height: number | null }
export interface VisionCameras { overview: VisionCameraSpec; science: VisionCameraSpec }
// GET /api/vision/devices (A7) — see backend vention_printer_interface/api/app.py's
// vision_devices: `role` is resolved via resolve_roles against the persisted role map (so an
// unmapped device sitting at a role's default index can still show that role — resolved, but
// not operator-confirmed, is exactly what `roles_resolved`/`unresolved` distinguish for).
// `has_frame` mirrors vision/cameras.py's enumerate_devices probe: whether a fresh read() off
// this device actually returned a frame (null when the enumerator didn't report it).
export interface VisionDevice { index: number; stable_id: string | null; name: string | null; role: string | null; preview_url: string | null; has_frame: boolean | null }
// Overall camera-permission signal aggregated across every enumerated device — see backend
// vention_printer_interface/vision/cameras.py's camera_access_state. "unknown" = cameras were
// IDENTIFIED from OS metadata (by name/USB id) but never opened, so access isn't verified yet —
// NOT an error; the devices are still listable/assignable. ok/denied/no_devices as before.
export interface VisionDevicesResponse { devices: VisionDevice[]; camera_access: "ok" | "unknown" | "denied" | "no_devices" }
// GET/PUT /api/vision/roles body/response shape: a stable_id -> role ("overview"/"science") map.
export interface RunMeta { run: string; complete: boolean; status?: string; size_bytes: number; name?: string; notes?: string; started_at?: string | number | null; layer_count?: number | null; duration_s?: number | null; capture_count?: number | null; job_folder?: string | null; job_name?: string | null; locations?: string[]; meteor_heads?: RunHeadDriver[] | null }
// One head driver's setup as Meteor's cfg had it when the print started (runs from 0.42.0).
export interface RunHeadDriver { pcc: number; hdc: number; waveform: string | null; head_voltage: number | null; voltage_adj: Array<number | null>; palette: number[] | null; max_drive_v?: number | null; drive_limit_v?: number | null }
// Lane A dimensional analysis — GET/POST /api/analysis/{run}/dimensional (see backend
// vention_printer_interface/analysis/dimensional.py DimensionalReport). Non-"ok" statuses are
// honest 200 reports with features:{} and compensation:null — never fabricated metrics.
export type AnalysisStatus = "ok" | "no_capture" | "no_calibration" | "roi_failed" | "not_run";
export interface Compensation { scale_x: number; scale_y: number; yaw_deg: number | null; human: string; notes: string[]; deadband_pct?: number }
// Lane B — CAD-vs-real deviation (see backend analysis/lane_b.py). Non-"ok" statuses
// (no_capture/no_calibration/no_contour/decode_failed) are honest reports, not errors.
export interface LaneBReport {
  run?: string; layer?: number; folder?: string; status: string; message?: string;
  capture_url?: string;
  points_px?: [number, number][];       // printed contour, capture pixels (heatmap overlay coords)
  deviations_mm?: number[];             // signed deviation per point (+ = outside CAD / over)
  mean_abs_mm?: number; rms_mm?: number; max_abs_mm?: number; max_at_mm?: [number, number];
  area_ratio?: number; n?: number; mm_per_px?: number;
}

export interface DimensionalReport {
  run: string; status: AnalysisStatus; generated_utc?: string; message?: string;
  captured_from?: { layer?: number; stage?: string } | null; px_per_mm?: number | null; mm_per_px?: number | null;
  rois?: Record<string, [number, number, number, number]> | null;
  features?: Record<string, Record<string, number | null>>;
  compensation?: Compensation | null;
  tool_provenance?: Record<string, unknown>;
  // How the scale/ROIs were derived and any honest cross-check warning — see backend
  // analysis/dimensional.py (roi_source/calibration_source/calibration_warning on DimensionalReport).
  roi_source?: string | null;
  calibration_source?: string | null;
  calibration_warning?: string | null;
}
// Optional operator-marked outer circle (still natural-pixel coords), mirrors backend
// app.py CircleAnchor (cx_px/cy_px/radius_px). When present, the backend derives px/mm and the
// four feature ROIs from it (roi_source="circle"); `rois` still takes precedence over `circle`.
export interface CircleAnchorBody { cx_px: number; cy_px: number; radius_px: number }
export interface AnalysisRequest { layer?: number; stage?: string; rois?: Record<string, [number, number, number, number]>; nominals?: Record<string, unknown>; circle?: CircleAnchorBody }
export type VisionRoleMap = Record<string, string>;
export interface CameraSettings { resolution?: [number, number] | string | null; fps?: number | null; format?: string | null; exposure?: number | null }
export interface VisionRolesPutResult { mapping: VisionRoleMap; roles_resolved: boolean; unresolved: string[] }
// Raw manifest record shape from GET /api/vision/captures — see backend
// vention_printer_interface/vision/capture.py's append_manifest call (run_id..host_timestamp_ns)
// plus the url/sidecar_url fields vention_printer_interface/api/app.py's vision_captures adds,
// pointing at GET /api/vision/runs/{run}/file.
export interface VisionCaptureRecord {
  run_id: string; layer: number; stage: string; registered: string; host_timestamp_ns: number;
  url?: string; sidecar_url?: string;
}
export interface VisionCalibrateBody { image_points: [number, number][]; world_points_mm: [number, number][]; mm_per_px: number; bed_extent_mm: [number, number, number, number] }
export interface VisionCalibrateResult { reprojection_error: number; calibration_version: string }
// Board geometry shared by the calibration session and the validate endpoint — mirrors backend
// vention_printer_interface/api/app.py's BoardSpecBody (both ChArUco and checkerboard fields;
// unused fields for a given `kind` are left at their zero-value default and ignored server-side).
export interface VisionBoardSpecBody {
  kind: "charuco" | "checkerboard";
  squares_x?: number;
  squares_y?: number;
  square_length_mm?: number;
  marker_length_mm?: number;
  aruco_dict?: string;
  cols?: number;
  rows?: number;
  square_size_mm?: number;
}
// GET/POST /api/vision/calibrate/session — see backend app.py's `_calib_session_state`.
export interface CalibCoverage { cells_filled: number; tilt_bins_filled: number; enough: boolean; gaps: string[]; total_views: number }
export interface VisionCalibSession { n_views: number; image_size?: [number, number] | null; spec: Record<string, unknown> | null; ready: boolean; coverage?: CalibCoverage }
export interface VisionValidateScaleResult { rms_mm: number; max_mm: number; scale_bias: number; n_points: number; target_mm: number; passed: boolean; per_point?: Array<{ error_mm: number }>; image_size?: [number, number]; n_outside?: number; area_known?: boolean; area_note?: string; scale_free_rms_mm?: number; scale_free_max_mm?: number; annotated_url?: string; raw_url?: string }
// Camera-center sweep (browser-driven): the client steps the recoater + captures a science frame
// per pose; the server scores each frame's bore offset and picks the centering recoater pose.
export interface CenterSweepSample { recoater_mm: number; offset_px: number | null }
export interface CenterSweepSession { active: boolean; poses: number[]; start_mm: number | null; samples: CenterSweepSample[]; done?: boolean }
export interface CenterSweepSampleResult { recoater_mm: number; found: boolean; offset_px: number | null; cx: number | null; cy: number | null; r: number | null; image_size: [number, number] }
export interface CenterSweepBest { pose_mm: number; offset_px: number; improved: boolean }
// POST /api/vision/calibrate/capture — see backend app.py's `vision_calibrate_capture`.
export interface VisionCalibCaptureResult { captured: boolean; count?: number; corners_found?: number; reason?: string }
// POST /api/vision/calibrate/finalize body — see backend app.py's CalibFinalizeBody.
export interface VisionCalibFinalizeBody {
  mm_per_px: number;
  bed_extent_mm: [number, number, number, number];
  image_size?: [number, number];
  use_last_capture_as_bed?: boolean;
  bed_image_points?: [number, number][];
  bed_world_points_mm?: [number, number][];
}
// POST /api/vision/calibrate/finalize result — see backend app.py's `vision_calibrate_finalize`.
export interface VisionCalibFinalizeResult {
  corrected: boolean;
  intrinsics_rms: number;
  reprojection_error: number;
  calibration_version: string;
  n_views: number;
  image_size?: [number, number];
}
// POST /api/vision/validate result — see backend app.py's `vision_validate`.
export interface VisionValidateResult { rms_mm: number; max_mm: number; per_point: unknown; scale_bias: number; n_points: number }
// The capture sidecar JSON served at a record's sidecar_url — see backend
// vention_printer_interface/vision/store.py's _SIDECAR_TEMPLATE. Every leaf is optional/nullable:
// a field the backend never populated for a given capture is absent or null, never invented.
export interface VisionCaptureSidecar {
  layer?: number | null;
  stage?: string | null;
  axis_positions_mm?: Record<string, number> | null;
  capture?: { requested?: unknown; actual?: unknown } | null;
  controls?: { exposure?: number | null; gain?: number | null } | null;
  calibration?: { version?: string | null } | null;
}

/** Meteor › Nozzles › Mute: head parts printing blank (as VPI set them) and the E-STOP option. */
export type MeteorSafety = {
  estop_stops_head: boolean;
  muted: { pcc: number; hdc: number; whole_board: boolean; parts: { head: number; part: "rows12" | "rows34" | "all" }[] }[];
  last_estop: { t: number; steps: { step: string; ok: boolean; error: string | null; ms: number }[] } | null;
};

export const api = {
  health: () => req<Health>("GET", "/api/health"),
  // IDS bridge (api/ids_bridge_routes.py): the IDS GUI posts its status to the operator; we read
  // it and queue commands the IDS GUI picks up. Types live in lib/ids_link.ts.
  idsStatus: () => req<IdsBridgeStatus>("GET", "/api/ids/status"),
  idsQueue: (command: string, value?: unknown) => req<{ id: string }>("POST", "/api/ids/commands", { command, value: value ?? null }),
  idsResult: (id: string) => req<IdsCommandResult>("GET", `/api/ids/commands/${encodeURIComponent(id)}`),
  /** Only a `vpi-serve --relay` operator answers this (itself, not the lab); others 404. */
  relayStatus: () => req<RelayInfo>("GET", "/relay/status"),
  remoteStatus: () => req<RemoteStatus>("GET", "/api/remote/status"),
  remoteConfig: (body: { passcode?: string; autostart?: boolean; link_dir?: string }) =>
    req<RemoteStatus>("PUT", "/api/remote/config", body),
  remoteStart: () => req<RemoteStatus>("POST", "/api/remote/start"),
  remoteStop: () => req<RemoteStatus>("POST", "/api/remote/stop"),
  remoteLogout: () => req<{ ok: boolean }>("POST", "/api/remote/logout"),
  status: () => req<StatusPayload>("GET", "/api/status"),
  offloadDrives: () => req<{ drives: Drive[] }>("GET", "/api/offload/drives"),
  offloadPlan: (dest: string) => req<{ plan: OffloadPlanRow[]; job: OffloadJob }>("GET", `/api/offload/plan?dest=${encodeURIComponent(dest)}`),
  offloadStart: (dest: string, opts?: { runs?: string[]; move?: boolean }) => req<OffloadJob>("POST", "/api/offload/start", { dest, runs: opts?.runs ?? null, move: opts?.move ?? false }),
  offloadJob: () => req<OffloadJob>("GET", "/api/offload/job"),
  offloadCancel: () => req<OffloadJob>("POST", "/api/offload/cancel"),
  timing: () => req<TimingConfig>("GET", "/api/config/timing"),
  setTiming: (body: { print_min_wait_s?: number; print_poll_interval_s?: number }) => req<TimingConfig>("PUT", "/api/config/timing", body),
  discovery: () => req<Discovery>("GET", "/api/discovery"),
  connect: (body: { backend: string; ip?: string | null; heater_io?: [number, number] | null }) => req<StatusPayload>("POST", "/api/connect", body),
  disconnect: () => req<StatusPayload>("POST", "/api/disconnect"),
  arm: () => req<StatusPayload>("POST", "/api/arm"),
  disarm: () => req<StatusPayload>("POST", "/api/disarm"),
  estop: () => req<{ ok: boolean; steps: Record<string, string> }>("POST", "/api/estop"),
  estopRelease: () => req<StatusPayload>("POST", "/api/estop/release"),
  estopResetDrives: () => req<StatusPayload>("POST", "/api/estop/reset-drives"),
  clearFault: () => req<StatusPayload>("POST", "/api/clear-fault"),
  home: (axes: number[]) => req<StatusPayload>("POST", "/api/motion/home", { axes }),
  // Reference every axis at its current reported position WITHOUT homing (machine kept power).
  referenceCurrent: () => req<StatusPayload>("POST", "/api/reference/current"),
  // Re-launch the operator process in place (refused while a print is running). The server exits
  // right after replying, so the UI briefly shows "operator unreachable" then reconnects.
  operatorRestart: () => req<{ ok: boolean; restarting_in_s: number }>("POST", "/api/operator/restart"),
  move: (axis: number, mode: "abs" | "rel", mm: number) => req<{ applied_mm: number }>("POST", "/api/motion/move", { axis, mode, mm }),
  stop: () => req<StatusPayload>("POST", "/api/motion/stop", {}),
  backlashStart: (body: { axis: number; positions?: number[]; d_mm?: number; reps?: number; verify?: boolean }) => req<BacklashSession>("POST", "/api/motion/backlash/session", body),
  backlashStatus: () => req<BacklashSession>("GET", "/api/motion/backlash/session"),
  backlashCancel: () => req<BacklashSession>("POST", "/api/motion/backlash/cancel"),
  backlashApply: (axis: number) => req<PrintSettingsPayload>("POST", "/api/motion/backlash/apply", { axis }),
  backlashHistory: () => req<{ calibrations: BacklashHistoryItem[] }>("GET", "/api/motion/backlash/history"),
  backlashRecord: (id: string) => req<BacklashRecord>("GET", `/api/motion/backlash/history/${encodeURIComponent(id)}`),
  // Seaborn figure exports (optional `plots` extra; 503 if not installed). Return PNG/PDF blobs.
  plotBacklash: (fmt: "png" | "pdf") => reqBlob("GET", `/api/plots/backlash.${fmt}`),
  plotLayerAccuracy: (run: string, fmt: "png" | "pdf") => reqBlob("GET", `/api/plots/layer-accuracy/${encodeURIComponent(run)}.${fmt}`),
  plotValidation: (residuals_mm: number[], target_mm: number, fmt: "png" | "pdf") => reqBlob("POST", `/api/plots/validation.${fmt}`, { residuals_mm, target_mm }),
  plotSweep: (rows: Array<Record<string, unknown>>, fmt: "png" | "pdf") => reqBlob("POST", `/api/plots/sweep.${fmt}`, { rows }),
  axisMotion: (n: number) => req<AxisMotion>("GET", `/api/axes/${n}/motion`),
  setAxisMotion: (n: number, body: { max_speed?: number; max_accel?: number }) => req<AxisMotion>("PUT", `/api/axes/${n}/motion`, body),
  limits: () => req<Record<string, unknown>>("GET", "/api/safety-limits"),
  setLimits: (body: Record<string, unknown>) => req<Record<string, unknown>>("PUT", "/api/safety-limits", body),
  cameraSettings: () => req<Record<string, unknown>>("GET", "/api/camera-settings"),
  setCameraSettings: (body: Record<string, unknown>) => req<Record<string, unknown>>("PUT", "/api/camera-settings", body),
  sharedSettings: () => req<SharedSettingsStatus>("GET", "/api/shared-settings"),
  sharedSync: () => req<{ pushed: string[]; pulled: string[]; deferred: string[]; conflicts: string[] }>("POST", "/api/shared-settings/sync"),
  heaterOn: () => req<StatusPayload>("POST", "/api/heater/on"),
  heaterOff: () => req<StatusPayload>("POST", "/api/heater/off"),
  printSettings: () => req<PrintSettingsPayload>("GET", "/api/print-settings"),
  setPrintSettings: (patch: Record<string, unknown>) => req<PrintSettingsPayload>("PUT", "/api/print-settings", patch),
  printStart: (body: { single_step: boolean; name?: string; notes?: string; accept_feed_risk?: boolean; accept_prime_risk?: boolean }) => req<StatusPayload["print"]>("POST", "/api/print/start", body),
  printFeedBudget: () => req<FeedBudgetPayload>("GET", "/api/print/feed-budget"),
  printPause: () => req<StatusPayload["print"]>("POST", "/api/print/pause"),
  printResume: () => req<StatusPayload["print"]>("POST", "/api/print/resume"),
  printMaintenance: () => req<StatusPayload["print"]>("POST", "/api/print/maintenance"),
  printMaintenanceEnd: () => req<StatusPayload["print"]>("POST", "/api/print/maintenance/end"),
  printStep: () => req<StatusPayload["print"]>("POST", "/api/print/step"),
  printAbort: () => req<StatusPayload["print"]>("POST", "/api/print/abort"),
  setSingleStep: (on: boolean) => req<StatusPayload["print"]>("POST", "/api/print/single-step", { on }),
  printSteps: () => req<{ steps: Array<{ index: number; phase: string; layer: number; kind: string; axis: number | null; value: number | null; label: string }> }>("GET", "/api/print/steps"),
  printSeek: (index: number) => req<StatusPayload["print"]>("POST", "/api/print/seek", { index }),
  recordingStart: (body: { name: string; notes: string }) => req<{ run: string }>("POST", "/api/recording/start", body),
  recordingStop: () => req<{ run: string | null; stopped: boolean }>("POST", "/api/recording/stop"),
  recordings: () => req<{ runs: RunMeta[] }>("GET", "/api/recordings"),
  // Fetch a run's raw CSV/text file (motion_profiles.csv, layer_accuracy.csv, ...). "" when absent.
  recordingFileText: async (run: string, file: string): Promise<string> => {
    try {
      const res = await fetch(`${base}/api/recordings/${encodeURIComponent(run)}/${file}`);
      return res.ok ? await res.text() : "";
    } catch {
      return "";
    }
  },
  diffScores: (run: string, stage: string, refStage: string | null) =>
    req<DiffScores>("GET", `/api/analysis/${encodeURIComponent(run)}/diff-scores?stage=${encodeURIComponent(stage)}${refStage ? `&ref_stage=${encodeURIComponent(refStage)}` : ""}`),
  printCheck: (run: string, layer: number, folder: string) =>
    req<PrintCheckReport>("GET", `/api/analysis/${encodeURIComponent(run)}/print-check?layer=${layer}&folder=${encodeURIComponent(folder)}`),
  printCheckSummary: (run: string, folder: string) =>
    req<PrintCheckSummary>("GET", `/api/analysis/${encodeURIComponent(run)}/print-check-summary?folder=${encodeURIComponent(folder)}`),
  nozzleCheckJob: (first: number, last: number, groups = 16) => req<{ folder: string; path: string }>("POST", "/api/nozzle-check/job", { first, last, groups }),
  nozzleCheck: (run: string, folder: string, layer: number | null = null) =>
    req<NozzleCheckResult>("GET", `/api/analysis/${encodeURIComponent(run)}/nozzle-check?folder=${encodeURIComponent(folder)}${layer != null ? `&layer=${layer}` : ""}`),
  laneB: (run: string, layer: number, folder: string, stage = "post_jet") => req<LaneBReport>("GET", `/api/analysis/${encodeURIComponent(run)}/lane-b?layer=${layer}&folder=${encodeURIComponent(folder)}&stage=${stage}`),
  analysisGet: (run: string) => req<DimensionalReport>("GET", `/api/analysis/${encodeURIComponent(run)}/dimensional`),
  analysisRun: (run: string, body: AnalysisRequest = {}) => req<DimensionalReport>("POST", `/api/analysis/${encodeURIComponent(run)}/dimensional`, body),
  recordingSetMeta: (run: string, body: { name?: string; notes?: string }) => req<{ name: string; notes: string }>("PUT", `/api/recordings/${encodeURIComponent(run)}/meta`, body),
  recordingDelete: (run: string) => req<{ run: string; deleted: boolean }>("DELETE", `/api/recordings/${encodeURIComponent(run)}`),
  // Move an offloaded run from its drive back to the local experiments root (copy, verify, delete drive copy).
  recordingRestore: (run: string) => req<{ run: string; restored: boolean; files: number }>("POST", `/api/recordings/${encodeURIComponent(run)}/restore`),
  // Reveal a run's metadata on disk in the OS file browser (operator is local). Returns the path.
  recordingReveal: (run: string) => req<{ run: string; path: string; revealed: boolean; note: string }>("POST", `/api/recordings/${encodeURIComponent(run)}/reveal`),
  nozzleUsage: (folder: string, missing: string | null = null) =>
    req<NozzleUsage>("GET", `/api/jobs/by-folder/${encodeURIComponent(folder)}/nozzle-usage${missing != null ? `?missing=${encodeURIComponent(missing)}` : ""}`),
  jobs: () => req<{ jobs: Array<Omit<StatusPayload["job"] & object, "current_layer">>; roots: string[] }>("GET", "/api/jobs"),
  selectJob: (path: string) => req<{ job: StatusPayload["job"]; print_settings: PrintSettingsPayload }>("POST", "/api/jobs/select", { path }),
  clearJob: () => req<{ job: null }>("POST", "/api/jobs/clear"),
  // Meteor firing readiness: is a complete sliced job loaded in the hot folder MetPrint fires from?
  meteorStatus: () => req<MeteorStatus>("GET", "/api/meteor/status"),
  meteorTelemetry: () => req<MeteorTelemetry>("GET", "/api/meteor/telemetry"),
  meteorOverview: () => req<MeteorOverview>("GET", "/api/meteor/overview"),
  meteorSpit: (body: MeteorSpitBody) => req<MeteorSpitResult>("POST", "/api/meteor/spit", body),
  meteorAutoSpit: () => req<MeteorAutoSpit>("GET", "/api/meteor/auto-spit"),
  setMeteorAutoSpit: (body: { enabled: boolean; interval_s: number; count: number }) => req<MeteorAutoSpit>("PUT", "/api/meteor/auto-spit", body),
  meteorClean: (body: MeteorCleanBody) => req<MeteorClean>("POST", "/api/meteor/clean", body),
  meteorCleanCancel: () => req<unknown>("POST", "/api/meteor/clean/cancel"),
  meteorTickle: (enabled: boolean, confirm_during_print = false) => req<unknown>("POST", "/api/meteor/tickle", { enabled, confirm_during_print }),
  meteorTickleFrequency: (hz: number, confirm_during_print = false, confirm_overclock = false) => req<unknown>("POST", "/api/meteor/tickle-frequency", { hz, confirm_during_print, confirm_overclock }),
  meteorWaveforms: () => req<WaveformReport>("GET", "/api/meteor/waveforms"),
  meteorWaveformSpecs: (body: { id?: string; sclk_ns?: number; max_hz?: number; source?: string; head_drop_class?: number }) => req<unknown>("PUT", "/api/meteor/waveform-specs", body),
  meteorUnblocker: () => req<UnblockerStatus>("GET", "/api/meteor/unblocker"),
  meteorUnblockerStart: (body: UnblockerBody) => req<UnblockerStatus>("POST", "/api/meteor/unblocker/start", body),
  meteorUnblock: (park = true) => req<UnblockerStatus>("POST", "/api/meteor/unblock", { ink_flowing: true, park }),
  meteorInstallLibrary: () => req<{ installed: string[]; skipped: string[]; no_slot: string[]; restart_required: boolean }>("POST", "/api/meteor/waveforms/install-library"),
  meteorWaveformLibrary: () => req<{ files: string[] }>("GET", "/api/meteor/waveforms/library"),
  meteorInstallWaveform: (body: { name?: string; txt?: string; plt?: string | null; library_name?: string; slot?: number }) => req<{ slot: number; path: string; restart_required: boolean }>("POST", "/api/meteor/waveforms/install", body),
  meteorUnblockerStop: () => req<UnblockerStatus>("POST", "/api/meteor/unblocker/stop"),
  meteorUnblockerRestore: () => req<UnblockerStatus>("POST", "/api/meteor/unblocker/restore"),
  meteorHeadPower: (on: boolean) => req<unknown>("POST", "/api/meteor/head-power", { on }),
  meteorForcePd: () => req<unknown>("POST", "/api/meteor/force-pd"),
  meteorQueue: (operate: string, jobid = "", confirm_during_print = false) => req<unknown>("POST", "/api/meteor/queue", { operate, jobid, confirm_during_print }),
  meteorPrintMode: (name: string) => req<unknown>("POST", "/api/meteor/print-mode", { name }),
  meteorCalibration: () => req<MeteorCalibration>("GET", "/api/meteor/calibration"),
  meteorHealth: () => req<MeteorHealth>("GET", "/api/meteor/health"),
  meteorOutputs: () => req<MeteorOutputs>("GET", "/api/meteor/outputs"),
  meteorOutputConfig: (n: number, name: string, rule: OutputRule) => req<MeteorOutputs>("PUT", `/api/meteor/outputs/${n}`, { name, rule }),
  meteorOutputSet: (n: number, on: boolean, confirm_during_print = false) => req<MeteorOutputs>("POST", `/api/meteor/outputs/${n}/set`, { on, confirm_during_print }),
  meteorSafety: () => req<MeteorSafety>("GET", "/api/meteor/safety"),
  meteorSafetySet: (estop_stops_head: boolean) => req<MeteorSafety>("PUT", "/api/meteor/safety", { estop_stops_head }),
  meteorMute: (b: { pcc: number; hdc: number; head: number; part: "rows12" | "rows34" | "all"; on: boolean; confirm_during_print?: boolean }) =>
    req<MeteorSafety>("POST", "/api/meteor/mute", b),
  meteorUnmuteAll: (confirm_during_print = false) => req<MeteorSafety>("POST", "/api/meteor/unmute-all", { confirm_during_print }),
  meteorSetRules: (pause_on_error: boolean, temp_limit_c: number | null) => req<MeteorHealth>("PUT", "/api/meteor/health/rules", { pause_on_error, temp_limit_c }),
  meteorWatchdog: (enabled: boolean, timeout_s: number) => req<MeteorHealth>("PUT", "/api/meteor/watchdog", { enabled, timeout_s }),
  meteorRediscover: () => req<MeteorHealth>("POST", "/api/meteor/health/rediscover"),
  meteorSwaths: () => req<MeteorSwaths>("GET", "/api/meteor/swaths"),
  placement: () => req<PlacementStatus>("GET", "/api/placement"),
  placementJob: (part_x_mm: number | null) => req<PlacementStatus>("PUT", "/api/placement/job", { part_x_mm }),
  placementSettings: (body: { auto?: boolean; cylinder_diameter_mm?: number }) => req<PlacementStatus>("PUT", "/api/placement/settings", body),
  placementGeometry: (body: GeometryBody) => req<PlacementStatus>("POST", "/api/placement/geometry", body),
  placementApply: () => req<PlacementStatus>("POST", "/api/placement/apply"),
  placementPd: (run: string) => req<PlacementStatus>("POST", "/api/placement/pd", { run }),
  placementRulerPrint: () => req<{ folder: string; layout: string; predicted: boolean }>("POST", "/api/placement/ruler/print"),
  /** value_mm null = cancel (nothing saved); either way Meteor's Image X and the job are put back. */
  placementRulerFinish: (value_mm: number | null, picks = "") => req<PlacementStatus>("POST", "/api/placement/ruler/finish", { value_mm, picks }),
  meteorEncoder: () => req<EncoderLive>("GET", "/api/meteor/encoder"),
  analysisEncoder: (run: string) => req<EncoderReport>("GET", `/api/analysis/${encodeURIComponent(run)}/encoder`),
  encoderCalibration: () => req<{ calibration: EncoderCalibration | null; history: (Partial<EncoderCalibration> & { action: string })[]; nominal_mm_per_px: number }>("GET", "/api/encoder/calibration"),
  encoderCalibrate: (body: { source: "run"; run: string } | { source: "live" } | { source: "sweep" }) =>
    req<{ calibration: EncoderCalibration }>("POST", "/api/encoder/calibration", body),
  encoderCalibrationClear: () => req<{ calibration: null }>("DELETE", "/api/encoder/calibration"),
  encoderSweep: () => req<SweepStatus>("GET", "/api/encoder/sweep"),
  encoderSweepStart: (body: Partial<Pick<SweepPlanInfo, "from_mm" | "to_mm" | "speeds" | "reps" | "stops" | "dwell_s">>) =>
    req<SweepSnapshot>("POST", "/api/encoder/sweep", body),
  encoderSweepCancel: () => req<SweepSnapshot>("POST", "/api/encoder/sweep/cancel"),
  meteorSetCalibration: (sections: Record<string, unknown>, confirm_during_print = false) => req<{ calibration: MeteorCalibration }>("PUT", "/api/meteor/calibration", { sections, confirm_during_print }),
  meteorConfig: () => req<MeteorCfg>("GET", "/api/meteor/config"),
  meteorSetConfig: (body: MeteorCfgEdit) => req<MeteorCfg>("PUT", "/api/meteor/config", body),
  meteorWaveformFiles: () => req<{ files: string[] }>("GET", "/api/meteor/waveform-files"),
  meteorRestart: (launch?: string) => req<{ restarted?: string; launched?: string; detail?: string }>("POST", "/api/meteor/restart", { confirm: true, launch: launch ?? null }),
  jobLayerUrl: (layer: number, jobFolder = "") => `${base}/api/jobs/current/layers/${layer}.png?job=${encodeURIComponent(jobFolder)}`,
  // serve a specific job folder's layer (incl. archived jobs), regardless of the selected job
  jobLayerByFolderUrl: (layer: number, folder: string) => `${base}/api/jobs/by-folder/${encodeURIComponent(folder)}/layers/${layer}.png`,
  // the slicer's isometric splash/preview image for a job folder (PNG); 404 when none exists
  jobPreviewUrl: (folder: string) => `${base}/api/jobs/by-folder/${encodeURIComponent(folder)}/preview.png`,
  // Animated-GIF timelapse of a run (#4). source "science" (per-layer stills for `stage`, default =
  // the fullest stage) or "overview" (time-ordered wide-view frames). Usable as an <img src> or link.
  recordingTimelapseUrl: (run: string, opts: { source?: "science" | "overview"; stage?: string; fps?: number } = {}) => {
    const q = new URLSearchParams({ source: opts.source ?? "science", fps: String(opts.fps ?? 6) });
    if (opts.source !== "overview" && opts.stage) q.set("stage", opts.stage);
    return `${base}/api/recordings/${encodeURIComponent(run)}/timelapse.gif?${q.toString()}`;
  },
  // AVFoundation cameras with stable unique ids + the science-camera binding for the unattended
  // (no-tab-open) server capture path (#/Phase 2). Empty `cameras` on non-macOS.
  // Data locations (jobs + runs) — persisted install-independently so a reinstall can't lose them.
  getConfigPaths: () => req<PathsInfo | Record<string, never>>("GET", "/api/config/paths"),
  setConfigPaths: (body: { jobs_root?: string | null; experiments_root?: string | null }) => req<PathsInfo & { restart_required: boolean }>("PUT", "/api/config/paths", body),
  // `ignored_names` / `names` (browser-safe names of ignored cameras) are absent on an older operator.
  avfCameras: () => req<{ cameras: Array<{ index: number; name: string; unique_id: string }>; science_uid: string | null; ignored_uids: string[]; ignored_names?: string[] }>("GET", "/api/vision/avf-cameras"),
  setScienceUid: (unique_id: string | null) => req<{ unique_id: string | null }>("PUT", "/api/vision/science-uid", { unique_id }),
  ignoredCameras: () => req<{ unique_ids: string[]; names?: string[] }>("GET", "/api/vision/ignored-cameras"),
  setIgnoredCameras: (unique_ids: string[]) => req<{ unique_ids: string[]; names?: string[] }>("PUT", "/api/vision/ignored-cameras", { unique_ids }),
  // Move a completed job's folder into the hot folder's _archive/ (Jobs-page housekeeping).
  archiveJob: (folder: string) => req<{ folder: string; archived_to: string }>("POST", "/api/jobs/archive", { folder }),
  macro: (name: string) => req<StatusPayload["print"]>("POST", `/api/macro/${name}`),
  priming: () => req<PrimingPayload>("GET", "/api/priming"),
  setPriming: (patch: Record<string, number>) => req<PrimingPayload>("PUT", "/api/priming", patch),
  primingRun: () => req<StatusPayload["print"]>("POST", "/api/priming/run"),
  primed: () => req<PrimedPayload>("GET", "/api/primed"),
  // per-camera settings (res/fps/format/exposure), persisted per role; applied on next open.
  primedCapture: () => req<PrimedPayload>("POST", "/api/primed/capture"),
  events: () => req<{ events: StatusPayload["events"] }>("GET", "/api/events"),
  autoLog: () => req<{ enabled: boolean }>("GET", "/api/auto-log"),
  setAutoLog: (enabled: boolean) => req<{ enabled: boolean }>("PUT", "/api/auto-log", { enabled }),
  visionStatus: () => req<VisionStatus>("GET", "/api/vision/status"),
  visionCameras: () => req<VisionCameras>("GET", "/api/vision/cameras"),
  visionDevices: () => req<VisionDevicesResponse>("GET", "/api/vision/devices"),
  visionUsbHealth: () => req<UsbHealth>("GET", "/api/vision/usb-health"),
  visionGetRoles: () => req<VisionRoleMap>("GET", "/api/vision/roles"),
  visionSetRoles: (mapping: VisionRoleMap) => req<VisionRolesPutResult>("PUT", "/api/vision/roles", { mapping }),
  visionGetSettings: () => req<Record<string, CameraSettings>>("GET", "/api/vision/settings"),
  visionSetSettings: (body: Record<string, CameraSettings>) => req<Record<string, CameraSettings>>("PUT", "/api/vision/settings", body),
  visionResetSettings: (role: "overview" | "science") => req<Record<string, CameraSettings>>("DELETE", `/api/vision/settings/${role}`),
  uvcCameras: () => req<UvcCamerasPayload>("GET", "/api/vision/uvc"),
  uvcControls: (uid: string) => req<{ controls: UvcControl[] }>("GET", `/api/vision/uvc/${encodeURIComponent(uid)}/controls`),
  uvcSetControl: (uid: string, key: string, value: number | boolean) => req<{ controls: UvcControl[] }>("PUT", `/api/vision/uvc/${encodeURIComponent(uid)}/controls`, { key, value }),
  uvcReset: (uid: string) => req<UvcResetPayload>("POST", `/api/vision/uvc/${encodeURIComponent(uid)}/reset`),
  visionCaptures: (run: string) => req<VisionCaptureRecord[]>("GET", `/api/vision/captures?run=${encodeURIComponent(run)}`),
  // Client-side science capture: heartbeat (keeps the server from doing its own cv2 grab), and the
  // still upload (raw encoded image as the body; layer/stage/cad_layer in the query).
  scienceClientHeartbeat: () => req<{ ok: boolean }>("POST", "/api/vision/science/client-heartbeat"),
  scienceClientFallback: (seq: number) => req<{ queued: boolean }>(
    "POST", `/api/vision/science/client-fallback?seq=${encodeURIComponent(seq)}`,
  ),
  scienceCaptureUpload: async (blob: Blob, p: { layer: number; stage: string; cadLayer?: number; camera?: import("./camera_lock.ts").CameraReport | null }): Promise<import("./camera_lock.ts").StillWarning[]> => {
    const q = new URLSearchParams({ layer: String(p.layer), stage: p.stage });
    if (p.cadLayer != null) q.set("cad_layer", String(p.cadLayer));
    if (p.camera) q.set("camera", JSON.stringify(p.camera));
    const res = await fetch(apiUrl(base, `/api/vision/science/capture?${q.toString()}`), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/webp" },
      body: blob,
    });
    if (!res.ok) throw new ApiError(res.status, `${res.status} science capture`);
    const body = await res.json().catch(() => null) as { warnings?: import("./camera_lock.ts").StillWarning[] } | null;
    // An operator from before 0.82 stores the photo but drops the camera values: say so.
    return body?.warnings ?? [{ code: "old_operator", text: "this Printerface version doesn't save camera values; update it" }];
  },
  // Upload one OVERVIEW timelapse frame (raw body) during a recording; stored under <run>/overview/.
  overviewTimelapseUpload: async (blob: Blob): Promise<boolean> => {
    const res = await fetch(apiUrl(base, "/api/vision/overview/capture"), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/webp" },
      body: blob,
    });
    if (!res.ok) throw new ApiError(res.status, `${res.status} overview capture`);
    return true;
  },
  visionCalibrate: (body: VisionCalibrateBody) => req<VisionCalibrateResult>("POST", "/api/vision/calibrate", body),
  visionCalibrateSessionStart: (spec?: VisionBoardSpecBody) => req<VisionCalibSession>("POST", "/api/vision/calibrate/session", { spec: spec ?? null }),
  visionCalibrateSessionGet: () => req<VisionCalibSession>("GET", "/api/vision/calibrate/session"),
  visionCalibrateCapture: () => req<VisionCalibCaptureResult>("POST", "/api/vision/calibrate/capture"),
  // Browser-side calibration capture: POST a science still (raw body). Calibration then uses the
  // SAME getUserMedia source as the print-time captures — and needs no server camera.
  visionCalibrateCaptureUpload: async (blob: Blob): Promise<VisionCalibCaptureResult> => {
    const res = await fetch(apiUrl(base, "/api/vision/calibrate/capture-upload"), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/png" },
      body: blob,
    });
    if (!res.ok) throw new ApiError(res.status, `${res.status} calibration capture`);
    return res.json() as Promise<VisionCalibCaptureResult>;
  },
  visionCalibrateFinalize: (body: VisionCalibFinalizeBody) => req<VisionCalibFinalizeResult>("POST", "/api/vision/calibrate/finalize", body),
  visionValidate: (spec: VisionBoardSpecBody, square_size_mm: number) => req<VisionValidateResult>("POST", "/api/vision/validate", { spec, square_size_mm }),
  // Browser-image scale validation: POST a chessboard still; scored in world-mm vs the certified pitch.
  // The operator finds the VISIBLE part of the chessboard (no corner count needed, 0.16.0+).
  flatField: () => req<{ flat_field: FlatFieldSummary | null }>("GET", "/api/vision/flat-field"),
  flatFieldRemove: () => req<{ flat_field: null }>("DELETE", "/api/vision/flat-field"),
  /** Learn the lighting correction from a photo of a blank surface. */
  flatFieldMake: (blob: Blob) => postPhoto<{ flat_field: FlatFieldSummary }>("/api/vision/flat-field", blob),
  /** Unevenness (0 = even) of a new blank photo, before and after the saved correction. */
  flatFieldCheck: (blob: Blob) => postPhoto<{ before: number; after: number }>("/api/vision/flat-field/check", blob),
  visionValidateScaleUpload: async (blob: Blob, p: { certifiedMm: number; targetMm?: number }): Promise<VisionValidateScaleResult> => {
    const q = new URLSearchParams({ certified_mm: String(p.certifiedMm) });
    if (p.targetMm != null) q.set("target_mm", String(p.targetMm));
    const res = await fetch(apiUrl(base, `/api/vision/validate/scale-upload?${q.toString()}`), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/png" },
      body: blob,
    });
    if (!res.ok) {
      // Keep the operator's reason (wrong size, not found, outside the calibrated area, …).
      const detail = await res.json().then((j: { detail?: string }) => j.detail).catch(() => undefined);
      throw new ApiError(res.status, detail ?? `${res.status} scale validation`);
    }
    return res.json() as Promise<VisionValidateScaleResult>;
  },
  // `url` is a backend-provided path (a record's sidecar_url from visionCaptures), already
  // carrying its own query string — passed straight through to req(), same as every other path.
  visionCaptureSidecar: (url: string) => req<VisionCaptureSidecar>("GET", url),
  // Camera-center sweep. start/status/best/apply/cancel are plain JSON; sample POSTs a raw frame.
  centerSweepStart: (body: { start_mm?: number; span_mm?: number; step_mm?: number }) => req<CenterSweepSession>("POST", "/api/vision/center-sweep/session", body),
  centerSweepStatus: () => req<CenterSweepSession>("GET", "/api/vision/center-sweep/session"),
  centerSweepBest: () => req<CenterSweepBest>("POST", "/api/vision/center-sweep/best"),
  centerSweepApply: (recoater_mm: number) => req<PrintSettingsPayload>("POST", "/api/vision/center-sweep/apply", { recoater_mm }),
  centerSweepCancel: () => req<{ active: boolean }>("POST", "/api/vision/center-sweep/cancel"),
  centerSweepSample: async (blob: Blob, recoaterMm: number): Promise<CenterSweepSampleResult> => {
    const res = await fetch(apiUrl(base, `/api/vision/center-sweep/sample?recoater_mm=${recoaterMm}`), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/png" },
      body: blob,
    });
    if (!res.ok) throw new ApiError(res.status, `${res.status} center-sweep sample`);
    return res.json() as Promise<CenterSweepSampleResult>;
  },
  // Automatic calibration (backend api/autocal_routes.py).
  autocalWindow: () => req<{ min_mm: number; max_mm: number }>("GET", "/api/vision/autocal/window"),
  autocalStart: (body: AutocalStartBody) => req<AutocalSession>("POST", "/api/vision/autocal/session", body),
  autocalStatus: () => req<AutocalSession | { active: false }>("GET", "/api/vision/autocal/session"),
  autocalSample: async (blob: Blob, recoaterMm: number): Promise<AutocalSampleResult> => {
    const res = await fetch(apiUrl(base, `/api/vision/autocal/sample?recoater_mm=${encodeURIComponent(String(recoaterMm))}`), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/png" },
      body: blob,
    });
    if (!res.ok) {
      const detail = await res.json().then((j: { detail?: string }) => j.detail).catch(() => undefined);
      throw new ApiError(res.status, detail ?? `${res.status} calibration photo upload`);
    }
    return res.json() as Promise<AutocalSampleResult>;
  },
  autocalSelfCheck: async (blob: Blob): Promise<SelfCheckResult> => {
    const res = await fetch(apiUrl(base, "/api/vision/autocal/selfcheck"), {
      method: "POST",
      headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/png" },
      body: blob,
    });
    if (!res.ok) {
      const detail = await res.json().then((j: { detail?: string }) => j.detail).catch(() => undefined);
      throw new ApiError(res.status, detail ?? `${res.status} self-check photo upload`);
    }
    return res.json() as Promise<SelfCheckResult>;
  },
  autocalSolve: () => req<AutocalReport>("POST", "/api/vision/autocal/solve"),
  /** Held-out accuracy of each detection method on this run's stored photos (~1-2 min). */
  autocalCompareDetection: () => req<DetectionComparison>("POST", "/api/vision/autocal/compare-detection"),
  /** Look-only: every identified point + marker outline on one small frame (no session, no motion). */
  autocalPreview: async (blob: Blob, b: { squaresX: number; squaresY: number; squareMm: number; markerMm: number; dict: string }): Promise<AutocalPreview> => {
    const q = new URLSearchParams({ squares_x: String(b.squaresX), squares_y: String(b.squaresY), square_mm: String(b.squareMm), marker_mm: String(b.markerMm), dict: b.dict });
    const res = await fetch(apiUrl(base, `/api/vision/autocal/preview?${q.toString()}`), {
      method: "POST", headers: { [CLIENT_HEADER]: "1", "Content-Type": blob.type || "image/jpeg" }, body: blob,
    });
    if (!res.ok) {
      const detail = await res.json().then((j: { detail?: string }) => j.detail).catch(() => undefined);
      throw new ApiError(res.status, detail ?? `${res.status} live preview`);
    }
    return res.json() as Promise<AutocalPreview>;
  },
  /** The capture-pose photo with the bed grid + calibrated area drawn on it (raw / corrected). */
  autocalOverlay: (view: "raw" | "corrected" | "residuals") => reqBlob("GET", `/api/vision/autocal/overlay.png?view=${view}`),
  /** The last solved sweep saved by the operator, or null when none (404) — the report on reload. */
  autocalLast: async (): Promise<LastSweep | null> => {
    try { return await req<LastSweep>("GET", "/api/vision/autocal/last"); }
    catch (e) { if (e instanceof ApiError && e.status === 404) return null; throw e; }
  },
  autocalSave: () => req<{ calibration_version: string }>("POST", "/api/vision/autocal/save"),
  autocalCancel: () => req<{ active: false }>("POST", "/api/vision/autocal/cancel"),
  /** Start another board placement in the same run (the board is moved, then swept again). */
  autocalNewPlacement: () => req<{ placement: number; session: AutocalSession }>("POST", "/api/vision/autocal/placement"),
  /** Settings → Calibrations: every saved calibration (newest first), one in detail, restore one. */
  calibrations: () => req<CalibrationSummary[]>("GET", "/api/vision/calibrations"),
  calibration: (version: string) => req<CalibrationDetail>("GET", `/api/vision/calibrations/${encodeURIComponent(version)}`),
  activateCalibration: (version: string) =>
    req<{ active: string }>("POST", `/api/vision/calibrations/${encodeURIComponent(version)}/activate`, {}),
};

export interface AutocalStartBody {
  spec: VisionBoardSpecBody;  // ChArUco (sessionSpecFromDef) or the certified plate (autocalSpec)
  window_min_mm: number;
  window_max_mm: number;
  step_mm?: number;
  max_offset_mm?: number;
  placement: "substrate" | "cylinder";
  board_thickness_mm: number;
}
export interface AutocalSession {
  active: true;
  poses: number[];
  pre_approach_mm: number;
  capture_mm: number;
  window: { min_mm: number; max_mm: number };
  placement: "substrate" | "cylinder";
  board_thickness_mm: number;
  image_size: [number, number] | null;
  samples: Array<{ recoater_mm: number; usable: boolean; corners: number; placement?: number }>;
  placement_index?: number;
  coverage_cells: boolean[][];
}
export interface DetectionComparison {
  n_photos: number;
  methods: Array<{
    method: string; label: string; n_photos: number; n_heldout?: number; error?: string;
    lens_mm?: number | null; lens_px?: number; shift_rms_mm?: number;
    heldout_mean_mm?: number | null; heldout_sd_mm?: number | null; heldout_worst_mm?: number | null;
  }>;
}
export interface AutocalPreview {
  found: boolean;
  image_size: [number, number];
  points: Array<{ x: number; y: number; id: number; kind: "corner" | "marker" }>;
  markers: [number, number][][];
}
export interface AutocalSampleResult {
  chessboard_corners?: number;
  marker_points?: number;
  usable: boolean;
  corners: number;
  image_size: [number, number];
  corners_px?: [number, number][];
  reason: string | null;
  coverage_cells?: boolean[][];
}
export interface AutocalReport {
  passed: boolean;
  reasons: string[];
  reprojection_rms_px: number;
  reprojection_rms_mm?: number | null;
  px_mm?: number | null;
  reprojection_limit_mm?: number;
  residuals?: Record<string, ResidualGroup>;
  shift_rms_mm: number;
  shift_worst_mm: number;
  scale_ratio: number;
  n_views: number;
  image_size: [number, number];
  bed_extent_mm: [number, number, number, number];
  mm_per_px: number;
  valid_region_mm: [number, number][];
  placement: "substrate" | "cylinder";
  board_thickness_mm: number;
  plane_note: string;
  scale_reference?: "board" | "encoder";  // 0.23.0+: "board" = a certified plate is the ruler
  dropped_views?: { recoater_mm: number; reason: string }[];  // plate photos that could not be numbered
}

/** GET /api/shared-settings (control/shared_settings.py): per-item sync state with the shared folder. */
export interface SharedItemStatus { state: string; machine: string | null; at: number | null }
export interface SharedSettingsStatus { enabled: boolean; folder: string | null; machine: string; items: Record<string, SharedItemStatus> }
