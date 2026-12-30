"""FastAPI app (spec §5). GET /api/status and /ws/telemetry are the same payload.

Cross-origin policy is copied from FLIR/T&C: cross-origin state-changing /api/ requests must carry
``X-VPI-Client: 1``; CORS allows the hosted-site origin plus localhost.
"""

from __future__ import annotations

import asyncio
import csv
import dataclasses
import functools
import io
import json
import logging
import math
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vention_printer_interface import __version__
from vention_printer_interface.analysis import plotting
from vention_printer_interface.analysis.diff_map import diff_image, encode_png, score_rows
from vention_printer_interface.analysis.dimensional import (
    DEFAULTS,
    _read_mm_per_px,
    _select_capture,
    _sidecar_path_for,
    analyze_run,
    load_report,
)
from vention_printer_interface.analysis.encoder_compare import (
    NOMINAL_MM_PER_PX,
    encoder_from_rows,
    gantry_from_rows,
    read_csv_rows,
)
from vention_printer_interface.analysis.encoder_compare import compare as compare_encoder
from vention_printer_interface.analysis.ladder_check import analyze_ladder
from vention_printer_interface.analysis.lane_b import analyze_lane_b_from_pngs
from vention_printer_interface.analysis.nozzle_ladder import write_ladder_job
from vention_printer_interface.analysis.nozzle_usage import (
    image_offset_px,
    job_usage,
    parse_missing,
    usage_map_png,
)
from vention_printer_interface.analysis.print_check import check_layer, overlay_png
from vention_printer_interface.api.autocal_routes import register_autocal_routes
from vention_printer_interface.api.calibration_history_routes import (
    register_calibration_history_routes,
)
from vention_printer_interface.api.ids_bridge_routes import IdsBridge, build_ids_bridge_router
from vention_printer_interface.api.meteor_routes import build_meteor_router
from vention_printer_interface.api.placement_routes import build_placement_router
from vention_printer_interface.api.remote_routes import build_remote_router
from vention_printer_interface.api.unblocker_routes import build_unblocker_router, overclock_guard
from vention_printer_interface.api.uvc_routes import register_uvc_routes
from vention_printer_interface.build_info import operator_build
from vention_printer_interface.control import encoder_calibration as encoder_cal
from vention_printer_interface.control import placement as pl_store
from vention_printer_interface.control.backlash_cal import (
    BacklashResult,
    default_positions,
    perturbed_positions,
    preflight_problems,
    validate_probe,
)
from vention_printer_interface.control.backlash_history import (
    list_backlash,
    load_backlash,
    save_backlash,
)
from vention_printer_interface.control.backlash_routine import BacklashRoutine
from vention_printer_interface.control.capture_gate import capture_settled
from vention_printer_interface.control.controller import REFERENCE_MATCH_TOL_MM, Controller
from vention_printer_interface.control.encoder_sampler import EncoderSampler, gantry_from_snapshot
from vention_printer_interface.control.encoder_sweep import DOCK_TOL_MM as SWEEP_DOCK_TOL_MM
from vention_printer_interface.control.encoder_sweep import MIN_SPAN_MM as SWEEP_MIN_SPAN_MM
from vention_printer_interface.control.encoder_sweep import PRINTHEAD as SWEEP_PRINTHEAD
from vention_printer_interface.control.encoder_sweep import (
    EncoderSweep,
    SweepOps,
    SweepPlan,
)
from vention_printer_interface.control.encoder_sweep import estimate_s as sweep_estimate_s
from vention_printer_interface.control.encoder_sweep import preflight_problems as sweep_preflight
from vention_printer_interface.control.events import EventLog
from vention_printer_interface.control.feed_budget import (
    feed_budget,
    live_feed_available_mm,
    print_feed_demand_mm,
)
from vention_printer_interface.control.flipped_compile import (
    axis_labels,
    calibration_for_layout,
    flipped_start_blockers,
)
from vention_printer_interface.control.heater_model import exposure
from vention_printer_interface.control.limits_store import load_limits, save_limits
from vention_printer_interface.control.macros import MACROS, macro_steps
from vention_printer_interface.control.meteor import HotFolderMeteorAdapter
from vention_printer_interface.control.meteor_health import MeteorHealth
from vention_printer_interface.control.meteor_outputs import MeteorOutputs
from vention_printer_interface.control.meteor_remote_adapter import LOCAL_HOSTS, parse_path_map
from vention_printer_interface.control.meteor_safety import MeteorSafety
from vention_printer_interface.control.meteor_service import (
    DEFAULT_MANUAL_SPIT_COUNT,
    MeteorService,
)
from vention_printer_interface.control.primed_state import (
    PrimedState,
    load_primed,
    plan_fingerprint,
    primed_positions,
    primed_status,
    save_primed,
)
from vention_printer_interface.control.priming import PrimingSettings, compile_priming_setup
from vention_printer_interface.control.priming_store import load_priming, save_priming
from vention_printer_interface.control.print_controller import PrintController, PrintState
from vention_printer_interface.control.print_settings import PRINTHEAD as _PRINTHEAD_AXIS
from vention_printer_interface.control.print_settings import (
    PrintSettings,
    compile_print,
    estimate_duration_s,
    roles,
)
from vention_printer_interface.control.print_settings_store import (
    load_print_settings,
    save_print_settings,
)
from vention_printer_interface.control.reference_store import load_reference, save_reference
from vention_printer_interface.control.safety import HARD_BOUNDS, SafetyLimits
from vention_printer_interface.control.settle import settle
from vention_printer_interface.control.shared_settings import SharedSync
from vention_printer_interface.control.unblocker import Unblocker
from vention_printer_interface.device import create_transport, registered_transports
from vention_printer_interface.device.printer import PrinterDevice
from vention_printer_interface.jobs.store import (
    JobInfo,
    JobStore,
    layer_png,
    layer_png_scaled,
    load_job,
    preview_png,
)
from vention_printer_interface.meteor_remote import MeteorClient, MeteorError, SpitInterlockError
from vention_printer_interface.meteor_remote.cfg import MeteorCfg, resolve_cfg_path
from vention_printer_interface.meteor_remote.waveform import (
    WaveformSpecs,
    slot_limit_hz,
    slot_report,
)
from vention_printer_interface.meteor_remote.waveform_library import (
    install_library,
    mark_slots_edited,
    restart_needed,
    slots_edited_at,
)
from vention_printer_interface.offload import (
    Drive,
    OffloadJob,
    drive_dict,
    list_drives,
    move_run,
    offload_plan,
)
from vention_printer_interface.paths_config import (
    APP_DIR_NAME,
    PathsConfig,
    ResolvedRoot,
    config_path,
    load_persistent_paths,
    resolve_experiments_root,
    resolve_jobs_root,
    save_persistent_paths,
)
from vention_printer_interface.protocol import routes as r
from vention_printer_interface.recording.libraries import (
    merge_runs,
    resolve_run_across,
    restore_source,
    run_roots,
)
from vention_printer_interface.recording.recorder import Recorder, list_runs_in
from vention_printer_interface.remote_access import RemoteAccess, RemoteGate
from vention_printer_interface.timing_config import TimingConfig, load_timing, save_timing
from vention_printer_interface.vision.avfoundation import list_avf_cameras
from vention_printer_interface.vision.board_gen import (
    PRESET_CUT_DIAMETER_MM,
    BoardSpecError,
    generate_charuco_dxf,
    generate_charuco_svg,
    resolve_preset,
    validate_charuco_spec,
    with_auto_dict,
)
from vention_printer_interface.vision.calibration_history import (
    archive_calibration,
    backfill_active,
)
from vention_printer_interface.vision.cameras import (
    CameraConfig,
    CameraSpec,
    camera_access_state,
    enumerate_devices,
    load_camera_settings,
    load_role_map,
    resolve_roles,
    save_camera_settings,
    save_role_map,
    unresolved_roles,
)
from vention_printer_interface.vision.capture import (
    VisionService,
    image_has_usable_content,
    store_uploaded,
)
from vention_printer_interface.vision.center_sweep import best_center_pose
from vention_printer_interface.vision.circle_detect import center_offset_px, detect_piston_circle
from vention_printer_interface.vision.coverage import coverage
from vention_printer_interface.vision.events import label_to_stage
from vention_printer_interface.vision.flat_field import (
    apply_flat_field,
    build_flat_field,
    load_flat_field,
    save_flat_field,
    unevenness,
)
from vention_printer_interface.vision.frame_integrity import frame_truncation
from vention_printer_interface.vision.frame_source import (
    AVFoundationFrameSource,
    FrameSource,
    UvcFrameSource,
)
from vention_printer_interface.vision.ignored_cameras import (
    drop_ignored_devices,
    exposed_names,
    load_ignored,
    save_ignored,
    with_names,
)
from vention_printer_interface.vision.overview import OverviewStreamer, encode_jpeg
from vention_printer_interface.vision.registration import (
    BoardDetection,
    BoardSpec,
    Calibration,
    apply_homography,
    bed_raster_error,
    calibrate_intrinsics,
    calibrate_intrinsics_boards,
    calibration_size_mismatch,
    calibration_validation_warning,
    compute_homography,
    detect_board,
    detect_chessboard_partial,
    load_calibration,
    load_validation,
    reprojection_error,
    rigid_transform_2d,
    save_calibration,
    save_validation,
    undistort_points,
    validate_dimensions,
    view_tilt_deg,
)
from vention_printer_interface.vision.still_check import parse_camera_report, review_still
from vention_printer_interface.vision.store import read_manifest, write_overview_frame
from vention_printer_interface.vision.usb_health import usb_camera_health
from vention_printer_interface.vision.uvc_backend import MacUvcBackend, UvcBackend
from vention_printer_interface.vision.validation_view import (
    annotate_validation,
    similarity_residuals,
)

log = logging.getLogger(__name__)

API_VERSION = "0.1"
LOCAL_ORIGIN_RE = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
CLIENT_HEADER = "x-vpi-client"
# GET /api/vision/board reports the ArUco dictionary it drew the board with (auto-picked unless
# the caller named one), so the UI can show it and hand it to the calibrate session.
BOARD_DICT_HEADER = "X-Board-Dict"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
RUN_FILES = frozenset(
    {
        "telemetry.csv",
        "events.json",
        "metadata.json",
        "manifest.json",
        "layers.csv",
        "motion_profiles.csv",
        "layer_accuracy.csv",
    }
)
VISION_FILE_MEDIA_TYPES = {".webp": "image/webp", ".png": "image/png", ".json": "application/json"}
_DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
SITE_CONSOLE_PATH = "/vention-printer-interface/"
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _safe_name(name: str) -> str:
    """A path segment we created ourselves (calibration version / stamp): never a traversal."""
    if not _SAFE_NAME.match(name) or ".." in name:
        raise HTTPException(400, f"unsafe name {name!r}")
    return name  # the GitHub Pages console under site_origin


def stale_console_reason(dist: Path) -> str | None:
    """Why the local console build must not be served, or None when it matches this operator.

    The build stamps ``dist/version.json`` (frontend/vite.config.ts); a missing or unreadable
    stamp is treated as stale, because there is no way to tell how old that build is."""
    if not (dist / "index.html").is_file():
        return "there is no console build on this computer"
    try:
        stamp = json.loads((dist / "version.json").read_text(encoding="utf-8"))
        built = str(stamp["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return (f"this computer's console build has an unknown version (no version stamp); "
                f"the operator is {__version__}")
    if built != __version__:
        return f"this computer's console build is {built}; the operator is {__version__}"
    return None


def _console_pointer_page(reason: str, site_url: str | None) -> str:
    """What "/" shows instead of a stale console: the reason and the current console's link."""
    import html

    go = (f'<meta http-equiv="refresh" content="4;url={html.escape(site_url)}">'
          if site_url else "")
    link = (f'<p>Opening the current console in a few seconds: '
            f'<a href="{html.escape(site_url)}">{html.escape(site_url)}</a></p>'
            if site_url else "<p>Build the console (frontend: npm run build) or use the site "
            "console.</p>")
    return (f'<!doctype html><meta charset="utf-8"><title>RFAM Printerface</title>{go}'
            '<body style="font:16px system-ui;margin:40px;max-width:640px">'
            "<h1 style=\"font-size:20px\">The console on this computer is out of date</h1>"
            f"<p>{html.escape(reason)}. It is not shown, so you never operate the printer "
            "through an old interface.</p>"
            f"{link}<p>The operator itself is running; only this copy of the console is old.</p>")
DEFAULT_HEATER_IO: tuple[int, int] = (1, 0)  # UNVERIFIED: identify during commissioning
OPERATOR_RESTART_DELAY_S = 0.4  # let the HTTP response flush before the process replaces itself


def schedule_operator_restart(delay_s: float = OPERATOR_RESTART_DELAY_S) -> None:
    """Replace THIS operator process with a fresh copy of itself (same interpreter, same argv),
    after a short delay so the POST /api/operator/restart response reaches the browser first.

    os.execv keeps the PID and re-runs the exact command line, so it works whether the operator
    was launched by `uv run`, a launchd/KeepAlive agent, or by hand — no external supervisor is
    required. Serving the console-script entry through the interpreter (sys.executable + sys.argv)
    avoids depending on the entry file's executable bit / shebang. Module-level so tests can patch
    it away without actually re-execing the test process."""

    def _do() -> None:
        time.sleep(delay_s)
        os.execv(sys.executable, [sys.executable, *sys.argv])

    threading.Thread(target=_do, daemon=True, name="operator-restart").start()


def _vision_file_url(run: str, rel_path: str) -> str:
    """URL for GET /api/vision/runs/{run}/file?path=<rel_path> (see that route below).
    `rel_path` is a run-relative POSIX path such as "vision/layer_0001/post_jet.png"."""
    return f"/api/vision/runs/{quote(run, safe='')}/file?path={quote(rel_path, safe='')}"


def _sidecar_rel_path(registered_rel_path: str) -> str:
    """The sidecar JSON's run-relative path for a registered image's run-relative path
    (vision/store.py writes the image and `<stage>.json` in the same directory). A deduped
    (uncalibrated) capture's `registered` is the raw `<stage>.raw.webp`; its sidecar is still
    `<stage>.json`, so the `.raw` infix must be stripped too."""
    raw_suffix = ".raw.webp"
    if registered_rel_path.endswith(raw_suffix):
        return f"{registered_rel_path[: -len(raw_suffix)]}.json"
    stem, _, _ext = registered_rel_path.rpartition(".")
    return f"{stem or registered_rel_path}.json"


def _spec_to_settings(spec: CameraSpec) -> dict[str, Any]:
    """The operator-facing settings view of a CameraSpec (GET /api/vision/settings)."""
    return {
        "resolution": [spec.width, spec.height],
        "fps": spec.fps,
        "format": spec.pixel_format,
        "exposure": spec.exposure,
    }


def _parse_resolution(resolution: list[int] | str) -> tuple[int, int]:
    """Accept [width, height] or a "WxH" string; return (width, height)."""
    if isinstance(resolution, str):
        w_str, _, h_str = resolution.lower().partition("x")
        return int(w_str), int(h_str)
    return int(resolution[0]), int(resolution[1])


def _settings_to_override(settings: CameraRoleSettings) -> dict[str, Any]:
    """Translate an operator settings payload into CameraSpec-field overrides (only set fields)."""
    override: dict[str, Any] = {}
    if settings.resolution is not None:
        override["width"], override["height"] = _parse_resolution(settings.resolution)
    if settings.fps is not None:
        override["fps"] = float(settings.fps)
    if settings.format is not None:
        override["pixel_format"] = settings.format
    if settings.exposure is not None:
        override["exposure"] = float(settings.exposure)
    return override


def install_cross_origin_policy(app: FastAPI, *, site_origin: str | None) -> None:
    def _cross_origin(request: Request) -> bool:
        origin = request.headers.get("origin")
        if not origin:
            return False
        host = request.headers.get("host", "")
        return origin.split("://", 1)[-1] != host

    @app.middleware("http")
    async def _client_header_guard(request: Request, call_next: Any) -> Any:
        if (
            request.method not in SAFE_METHODS
            and request.url.path.startswith("/api/")
            and _cross_origin(request)
            and request.headers.get(CLIENT_HEADER) != "1"
        ):
            detail = "browser requests must send the X-VPI-Client: 1 header"
            return JSONResponse({"detail": detail}, 403)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[site_origin] if site_origin else [],
        allow_origin_regex=LOCAL_ORIGIN_RE,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["content-type", CLIENT_HEADER],
        expose_headers=[BOARD_DICT_HEADER],
        allow_private_network=True,
        max_age=600,
    )


class BrowserCameraSettings(BaseModel):
    """One camera role's live-tuned settings, as the console keeps them (no camera ids)."""

    resolution: str
    frameRate: float  # noqa: N815 - the console's field name
    manual: dict[str, float] = {}


class BrowserCameraSettingsBody(BaseModel):
    overview: BrowserCameraSettings | None = None
    science: BrowserCameraSettings | None = None


class ConnectBody(BaseModel):
    backend: str
    ip: str | None = None
    heater_io: tuple[int, int] | None = None


class HomeBody(BaseModel):
    axes: list[int] = Field(default_factory=list)


class MoveBody(BaseModel):
    axis: int = Field(ge=1, le=4)
    mode: str = Field(pattern="^(abs|rel)$")
    mm: float


class StopBody(BaseModel):
    axes: list[int] = Field(default_factory=list)


class ControllerMover:
    """Adapts the live controller to the backlash routine's ``Mover`` protocol: absolute moves plus
    an in-process settle that polls the controller snapshot (same settle logic as the sweep)."""

    def __init__(self, controller: Any, settle_timeout_s: float = 30.0) -> None:
        self._ctrl = controller
        self._timeout_s = settle_timeout_s

    def move_abs(self, axis: int, mm: float) -> None:
        self._ctrl.move_absolute(axis, mm)

    def settle(self, axis: int) -> float:
        return settle(self._ctrl.snapshot, axis, timeout_s=self._timeout_s)


class BacklashStartBody(BaseModel):
    axis: int = Field(ge=1, le=2)  # 1 = build piston, 2 = feed piston
    positions: list[float] | None = None  # None -> safe defaults from the piston's max travel
    d_mm: float = Field(default=2.0, gt=0)
    reps: int = Field(default=8, ge=1, le=50)
    verify: bool = False  # re-measure at the midpoints BETWEEN the default depths (perturbed check)


class EncoderCalibrationBody(BaseModel):
    source: Literal["run", "live", "sweep"]
    run: str | None = None


class EncoderSweepBody(BaseModel):
    from_mm: float | None = None  # None -> printhead home + 20 mm
    to_mm: float | None = None  # None -> printhead end - 20 mm
    speeds: list[float] | None = Field(default=None, min_length=1, max_length=4)  # None -> plan
    reps: int = Field(default=2, ge=1, le=5)
    stops: int = Field(default=8, ge=0, le=20)
    dwell_s: float = Field(default=0.5, ge=0.2, le=3.0)


class BacklashApplyBody(BaseModel):
    axis: int = Field(ge=1, le=2)


class PlotValidationBody(BaseModel):
    residuals_mm: list[float]  # absolute per-gap scale errors (ScaleResult.residuals_mm)
    target_mm: float = Field(default=0.05, gt=0)


class PlotSweepBody(BaseModel):
    rows: list[dict[str, Any]]  # piston_sweep.py rows: commanded_mm, deviation_mm, direction, ...


class CenterSweepStartBody(BaseModel):
    start_mm: float | None = None  # center of the sweep; None -> current capture_recoater_mm
    span_mm: float = Field(default=8.0, gt=0)  # sweep ±span around start
    step_mm: float = Field(default=1.0, gt=0)


class CenterSweepApplyBody(BaseModel):
    recoater_mm: float = Field(ge=0)


class OffloadStartBody(BaseModel):
    dest: str  # a mounted drive path (from /api/offload/drives)
    runs: list[str] | None = None  # None -> copy every run not already on the drive
    move: bool = False  # True -> MOVE (copy, verify, then delete the local source to free space)


class AxisMotionBody(BaseModel):
    max_speed: float | None = None
    max_accel: float | None = None


class LimitsBody(BaseModel):
    max_speed: dict[int, float] | None = None
    max_accel: dict[int, float] | None = None
    travel_min: dict[int, float] | None = None
    travel_max: dict[int, float] | None = None
    heater_max_on_s: float | None = None
    telemetry_timeout_s: float | None = None
    near_limit_mm: float | None = None


class RecordingStartBody(BaseModel):
    name: str = "run"
    notes: str = ""


class RecordingMetaBody(BaseModel):
    """PUT /api/recordings/{run}/meta body: edit a run's name and/or notes (both optional)."""

    name: str | None = None
    notes: str | None = None


class MeteorSpitBody(BaseModel):
    count: int = Field(DEFAULT_MANUAL_SPIT_COUNT, ge=1, le=65535)
    # Idle only: drive the printhead to the spittoon first (armed-gated), then spit.
    park: bool = False
    # Required while a print is running or paused: the operator confirmed a second time.
    confirm_during_print: bool = False
    # Running print only: drop a queued (not yet fired) manual spit instead of adding one.
    cancel: bool = False
    # Target: pcc=0,hdc=0 = every configured head; pcc=N,hdc=0 = one PCC; pcc=N,hdc=M = one HDC.
    pcc: int = Field(0, ge=0, le=16)
    hdc: int = Field(0, ge=0, le=8)
    # Optional temporary spit frequency (the base frequency is restored afterwards).
    freq_hz: int | None = Field(None, ge=82, le=100_000)
    # No controller connected (position unknown): the operator confirms by eye that the head is
    # over the spittoon. Ignored whenever a real position exists; refused during a print.
    operator_confirms_position: bool = False
    # Maintenance jet (Jet & clean window): fire wherever the head is stopped, not only over the
    # spittoon. Refused while a print is printing (paused is fine).
    anywhere: bool = False
    # Run above the print waveform's highest frequency anyway (the 409 explains what that means).
    confirm_overclock: bool = False


class MeteorCleanBody(BaseModel):
    duration_s: float = Field(..., ge=0.1, le=120)
    freq_hz: int = Field(..., ge=82, le=100_000)
    pcc: int = Field(0, ge=0, le=16)
    hdc: int = Field(0, ge=0, le=8)
    park: bool = False
    confirm_during_print: bool = False
    operator_confirms_position: bool = False
    anywhere: bool = False  # maintenance clean wherever the head is stopped (see MeteorSpitBody)
    confirm_overclock: bool = False


class PrintStartBody(BaseModel):
    single_step: bool = False
    name: str = ""
    notes: str = ""
    # The operator saw the powder-budget warning (feed short, or its position unverifiable) and
    # chose to print anyway. A short feed then stops safely when the powder runs out.
    accept_feed_risk: bool = False
    # The operator chose to print on a bed that isn't ready for THIS plan (primed for another plan,
    # already used by a print, or captured before plans were recorded). Never-primed stays refused.
    accept_prime_risk: bool = False


class AutoLogBody(BaseModel):
    enabled: bool


class SingleStepBody(BaseModel):
    on: bool


class SeekBody(BaseModel):
    index: int


class LadderBody(BaseModel):
    first: int = Field(1, ge=1, le=2000)
    last: int = Field(2000, ge=1, le=2000)
    groups: int = Field(16, ge=2, le=64)
    dash_mm: float = Field(2.0, ge=0.5, le=10.0)


class JobSelectBody(BaseModel):
    path: str


class IntrinsicsView(BaseModel):
    object_points: list[tuple[float, float, float]]
    image_points: list[tuple[float, float]]


class IntrinsicsBody(BaseModel):
    image_size: tuple[int, int]
    views: list[IntrinsicsView]


class CalibrationValidationBody(BaseModel):
    image_points: list[tuple[float, float]]
    world_points_mm: list[tuple[float, float]]


class VisionCalibrateBody(BaseModel):
    image_points: list[tuple[float, float]]
    world_points_mm: list[tuple[float, float]]
    mm_per_px: float
    bed_extent_mm: tuple[float, float, float, float]
    intrinsics: IntrinsicsBody | None = None
    validation: CalibrationValidationBody | None = None


class RoleMapBody(BaseModel):
    """PUT /api/vision/roles body: the operator-confirmed stable_id -> role assignment."""

    mapping: dict[str, str]


class CameraRoleSettings(BaseModel):
    """One role's operator-facing camera settings (PUT /api/vision/settings)."""

    resolution: list[int] | str | None = None  # [width, height] or "WxH"
    fps: float | None = None
    format: str | None = None  # pixel format, e.g. "MJPG" / "YUY2"
    exposure: float | None = None


class CameraSettingsBody(BaseModel):
    """PUT /api/vision/settings body: per-role camera overrides (every role/field optional)."""

    overview: CameraRoleSettings | None = None
    science: CameraRoleSettings | None = None


class BoardSpecBody(BaseModel):
    """A calibration/validation board geometry (mirrors ``vision.registration.BoardSpec``)."""

    kind: Literal["charuco", "checkerboard"] = "charuco"
    squares_x: int = 0
    squares_y: int = 0
    square_length_mm: float = 0.0
    marker_length_mm: float = 0.0
    # None = auto-pick the smallest adequate 4x4 dictionary (same rule as GET /api/vision/board).
    aruco_dict: str | None = None
    cols: int = 0
    rows: int = 0
    square_size_mm: float = 0.0


class CalibSessionBody(BaseModel):
    """POST /api/vision/calibrate/session body: the board to capture (default ChArUco)."""

    spec: BoardSpecBody | None = None


class CalibFinalizeBody(BaseModel):
    """POST /api/vision/calibrate/finalize body: raster scale + bed-plane correspondence.

    The bed homography is built EITHER from ``use_last_capture_as_bed`` (the last captured
    ChArUco view's own board object points in mm become the world coordinates) OR from an
    explicit ``bed_image_points`` <-> ``bed_world_points_mm`` correspondence.
    """

    mm_per_px: float
    bed_extent_mm: tuple[float, float, float, float]
    image_size: tuple[int, int] | None = None
    use_last_capture_as_bed: bool = False
    bed_image_points: list[tuple[float, float]] | None = None
    bed_world_points_mm: list[tuple[float, float]] | None = None


class VisionValidateBody(BaseModel):
    """POST /api/vision/validate body: the checkerboard + its certified pitch (mm)."""

    spec: BoardSpecBody
    square_size_mm: float


_VALID_ROLES = {"overview", "science"}
_MIN_CALIB_VIEWS = 3
_DEFAULT_CALIB_SPEC = BoardSpec(
    kind="charuco",
    squares_x=7,
    squares_y=5,
    square_length_mm=20.0,
    marker_length_mm=15.0,
    aruco_dict="DICT_4X4_50",
)


def _grid_scale_bias(
    known_mm: np.ndarray, measured_mm: np.ndarray, pitch_mm: float
) -> float:
    """Ratio (measured mean pitch / certified pitch) over adjacent grid corner pairs.

    Adjacency is taken from the KNOWN grid (pairs one pitch apart); the measured distance of
    those same pairs is averaged. This is deliberately independent of the rigid alignment so a
    scale error that a scaled fit would hide is still surfaced (protocol §5.1, Analysis B).
    """
    known = np.asarray(known_mm, float)
    measured = np.asarray(measured_mm, float)
    n = len(known)
    iu, ju = np.triu_indices(n, k=1)
    known_d = np.sqrt(((known[iu] - known[ju]) ** 2).sum(axis=1))
    adjacent = np.abs(known_d - pitch_mm) < 0.25 * pitch_mm
    if not np.any(adjacent):
        return float("nan")
    measured_d = np.sqrt(((measured[iu[adjacent]] - measured[ju[adjacent]]) ** 2).sum(axis=1))
    return float(measured_d.mean() / pitch_mm)


def _board_spec(body: BoardSpecBody) -> BoardSpec:
    """Convert a request ``BoardSpecBody`` into a domain ``BoardSpec``. A ChArUco body with no
    ``aruco_dict`` gets the auto-picked dictionary (the board endpoint's rule)."""
    spec = BoardSpec(
        kind=body.kind,
        squares_x=body.squares_x,
        squares_y=body.squares_y,
        square_length_mm=body.square_length_mm,
        marker_length_mm=body.marker_length_mm,
        aruco_dict=body.aruco_dict or "DICT_4X4_50",
        cols=body.cols,
        rows=body.rows,
        square_size_mm=body.square_size_mm,
    )
    if spec.kind == "charuco" and body.aruco_dict is None:
        spec = with_auto_dict(spec)
    return spec


def _tcp_open(ip: str, port: int, timeout_s: float = 0.5) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout_s):
            return True
    except OSError:
        return False


class CircleAnchor(BaseModel):
    """Operator-marked Ø100 mm outer circle in the capture's pixel space."""

    cx_px: float
    cy_px: float
    radius_px: float


class DimensionalAnalyzeRequest(BaseModel):
    """Optional body for POST /api/analysis/{run}/dimensional.

    All fields optional: an empty POST analyzes the default (post_jet) gold-standard
    capture with auto-located ROIs and the default nominals.
    """

    layer: int | None = None
    stage: str = "post_jet"
    rois: dict[str, list[int]] | None = None
    circle: CircleAnchor | None = None
    nominals: dict[str, Any] | None = None


def _resolve_run_dir(root: Path, run: str) -> Path:
    """Validate a recordings run name and return its directory.

    Uses the same traversal guard as the other recordings routes (the resolved directory must sit
    directly under ``root``): a traversal / bad name -> 400, an otherwise-valid but nonexistent
    run -> 404.
    """
    run_dir = (root / run).resolve()
    if run_dir.parent != root.resolve():
        raise HTTPException(400, "bad run")
    if not run_dir.is_dir():
        raise HTTPException(404, "unknown run")
    return run_dir


def _run_reveal_target(root: Path, run: str) -> Path:
    """Absolute path to reveal in Finder for a run: its metadata.json when present, else the run
    directory. Same within-root guard as the recordings routes — a traversing/bad name or a
    nonexistent run raises ``ValueError`` (the caller maps it to a 400). Touches nothing on disk
    beyond an ``exists()`` check, so it is safe to unit-test."""
    run_dir = (root / run).resolve()
    if run_dir.parent != root.resolve() or not run_dir.is_dir():
        raise ValueError("bad run")
    meta = run_dir / "metadata.json"
    return meta if meta.exists() else run_dir


def _fresh_axis_motion() -> dict[int, dict[str, float | None]]:
    return {n: {"max_speed": None, "max_accel": None} for n in (1, 2, 3, 4)}


def _attach(app: FastAPI, backend: str, ip: str | None, heater_io: tuple[int, int] | None) -> None:
    kwargs: dict[str, Any] = {}
    if backend == "machinemotion":
        kwargs["ip"] = ip or r.DEFAULT_IP_ETHERNET
    transport = create_transport(backend, **kwargs)
    device = PrinterDevice(transport, heater_io=heater_io or app.state.default_heater_io)
    # Lower the persist guard BEFORE the new poll loop starts, so an early tick can't overwrite the
    # saved reference seed with the fresh (unreferenced) state before we restore from it.
    app.state.reference_restored = False
    app.state.controller.attach_device(device, backend=backend)
    app.state.backend = backend
    app.state.axis_motion = _fresh_axis_motion()
    # Reconnect restore: if the MM kept power its positions are unchanged, so re-reference the axes
    # whose saved position still matches — this keeps a software disconnect from showing unref.
    seed = load_reference(app.state.experiments_root)
    if seed is not None:
        ctrl = app.state.controller
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and ctrl.snapshot().get("telemetry") is None:
            time.sleep(0.05)
        ctrl.restore_reference(seed[0], seed[1], REFERENCE_MATCH_TOL_MM)
    app.state.reference_restored = True


def choose_jobs_root(
    env_value: str | None, shared: Path, shared_exists: bool, fallback: Path
) -> tuple[Path, str | None]:
    """Pure decision for the default sliced-jobs folder. No filesystem I/O.

    Priority: an explicit ``VPI_JOBS_ROOT`` env value (per-machine override for a clone that
    lives OUTSIDE Dropbox, e.g. the Windows print PC) → the script-relative shared Dropbox Hot
    Folder, but only when it actually exists here (true on the Mac, where the code is inside
    Dropbox) → a last-resort fallback with a loud warning. Never silently return a bogus
    script-relative path: on the Windows standalone clone parents[5] resolves to
    ``C:\\Users\\code\\rfam-web\\Hot Folder`` which does not exist, so we must warn, not pretend.
    """
    if env_value:
        return Path(env_value), None
    if shared_exists:
        return shared, None
    return fallback, (
        f"No sliced-jobs folder found: the shared Dropbox Hot Folder ({shared}) is not next to "
        f"this code (a clone outside Dropbox?), so falling back to {fallback}. Pass --jobs-root "
        f"or set VPI_JOBS_ROOT to the machine's Hot Folder path."
    )


def resolve_default_jobs_root() -> ResolvedRoot:
    """Resolve the sliced-jobs folder when no ``--jobs-root`` is given, reporting its source.

    Priority: ``VPI_JOBS_ROOT`` env -> the PERSISTENT config (``~/.config/.../paths.json`` — the
    install-independent durable fix, survives reinstalls to a new clone) -> the script-relative
    shared Dropbox Hot Folder when it exists here -> a backend/jobs fallback that is FLAGGED loudly
    (``is_fallback``) and logged, never silently trusted (that fallback is the recurring
    wrong-directory bug — an empty local folder after a reinstall).
    """
    shared = Path(__file__).resolve().parents[5] / "code" / "rfam-web" / "Hot Folder"
    fallback = Path(__file__).resolve().parents[2] / "jobs"  # backend/jobs
    resolved = resolve_jobs_root(
        cli=None,
        env=os.environ.get("VPI_JOBS_ROOT"),
        config=load_persistent_paths().jobs_root,
        shared=shared,
        shared_exists=shared.is_dir(),
        fallback=fallback,
    )
    if resolved.is_fallback:
        log.warning(
            "No sliced-jobs folder configured: falling back to %s (an install-local folder that is "
            "empty after a reinstall). Set it in the UI (Setup -> data locations), pass "
            "--jobs-root, "
            "set VPI_JOBS_ROOT, or write ~/.config/%s/paths.json.",
            fallback, APP_DIR_NAME,
        )
    return resolved


def default_jobs_root() -> Path:
    """The sliced-jobs folder when no ``--jobs-root`` is given (see resolve_default_jobs_root)."""
    return resolve_default_jobs_root().path


SHARED_FOLDER_NAME = "VPI shared settings"  # beside the Hot Folder in Dropbox
SHARED_SYNC_INTERVAL_S = 5.0


def create_app(
    *,
    backend: str = "none",
    ip: str | None = None,
    poll_interval_s: float = 0.2,
    print_poll_interval_s: float | None = None,
    experiments_root: Path | None = None,
    limits: SafetyLimits | None = None,
    frontend_dist: Path | None = None,
    autocal_photo_dir: Path | None = None,
    site_origin: str | None = None,
    heater_io: tuple[int, int] | None = None,
    # Fallback floor per wait step. With move-started detection (PrintController._blocking_done) a
    # wait after a real move ends as soon as the move finishes, so this only bites no-op moves and
    # is the safety margin against a stale "complete"; kept modest so the choreography stays fluid.
    print_min_wait_s: float = 0.25,
    print_step_timeout_s: float = 120.0,
    jobs_roots: list[Path] | None = None,
    vision_source: FrameSource | None = None,
    overview_source: FrameSource | None = None,
    device_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
    # Operator-side UVC camera controls. "auto" = the IOKit backend on macOS (the browser exposes
    # almost no camera controls there), none elsewhere; tests inject a fake.
    uvc_backend: UvcBackend | None | Literal["auto"] = "auto",
    # Meteor Remote API (MetPrint/MetIndustrial TCP server). None = hot-folder only (no spit, no
    # per-layer handshake). Tests inject a client.
    meteor_host: str | None = None,
    meteor_port: int = 5555,
    meteor_downlink_port: int = 5556,
    meteor_client: MeteorClient | None = None,
    meteor_cfg: Path | None = None,  # None = the cfg PrintEngine uses (registry) / $VPI_METEOR_CFG
    # Remote access (Cloudflare quick tunnel + passcode). The tunnel forwards to this port.
    port: int = 8020,
    remote_access: RemoteAccess | None = None,
    # Job paths on this machine -> the Meteor PC's (an operator on another PC): "SRC=DST".
    meteor_path_map: str | None = None,
    # Shared settings across computers (spec 2026-12-15): a folder (Dropbox) both operators sync
    # their process settings through. None = off; "auto" = "VPI shared settings" beside the
    # resolved Hot Folder (off when that is the install fallback).
    shared_settings: Path | Literal["auto"] | None = None,
) -> FastAPI:
    # Experiments (runs) root: explicit arg -> VPI_EXPERIMENTS_ROOT env -> persistent config ->
    # CWD/experiments (install-local fallback, flagged loudly). Mirrors the jobs-root logic so a
    # reinstall to a new clone can't silently point runs at an empty local folder.
    _exp = resolve_experiments_root(
        cli=experiments_root,
        env=os.environ.get("VPI_EXPERIMENTS_ROOT"),
        config=load_persistent_paths().experiments_root,
        default=Path.cwd() / "experiments",
    )
    root = _exp.path
    remote = remote_access or RemoteAccess(root, port)
    # Print-timing knobs: a persisted UI value OVERRIDES the CLI/plist default (the Settings UI is
    # the source of truth for these — set once, survives restarts). Unset -> keep the CLI default.
    _timing = load_timing()
    if _timing.print_min_wait_s is not None:
        print_min_wait_s = _timing.print_min_wait_s
    if _timing.print_poll_interval_s is not None:
        print_poll_interval_s = _timing.print_poll_interval_s
    _jobs_resolved = (
        ResolvedRoot(jobs_roots[0], "cli", False)
        if jobs_roots
        else resolve_default_jobs_root()
    )
    if shared_settings == "auto":
        shared_dir: Path | None = (None if _jobs_resolved.is_fallback
                                   else _jobs_resolved.path.parent / SHARED_FOLDER_NAME)
    else:
        shared_dir = shared_settings
    shared_sync = SharedSync(root, shared_dir, socket.gethostname()) if shared_dir else None
    if shared_sync is not None:
        try:  # adopt the shared copies BEFORE the settings below are loaded from disk
            shared_sync.sync(busy=False)
        except OSError as exc:
            log.warning("shared settings: first sync with %s failed (%s)", shared_dir, exc)
    jobs = JobStore(jobs_roots or [_jobs_resolved.path])
    vision_calibration_path = root / ".vision_calibration.json"
    flat_field_path = root / ".vision_flat_field.json"
    vision_roles_path = root / ".vision_roles.json"
    vision_settings_path = root / ".vision_settings.json"
    # Operator-set AVFoundation unique id for the science camera (Phase-2 unattended capture). When
    # present, the server captures science by this STABLE per-camera id instead of a fragile index —
    # so the RIGHT camera is grabbed even with no browser tab open. Unset => current behavior.
    science_uid_path = root / ".vision_science_uid.json"
    # AVFoundation unique ids the operator has perpetually IGNORED (FaceTime, iPhone, etc.), with
    # each camera's name so the browser (which only knows labels) can hide it too. An ignored
    # camera is dropped from device listing, role resolution and the science binding.
    ignored_cameras_path = root / ".vision_ignored_cameras.json"

    def load_science_uid() -> str | None:
        try:
            uid = json.loads(science_uid_path.read_text()).get("unique_id")
            return uid if isinstance(uid, str) and uid else None
        except (OSError, ValueError):
            return None

    def load_ignored_cameras() -> list[str]:
        return [e.unique_id for e in load_ignored(ignored_cameras_path)]

    def ignored_names_now() -> list[str]:
        """Ignored cameras' browser-safe names, backfilling names for ids stored without one."""
        entries = load_ignored(ignored_cameras_path)
        if not entries:
            return []
        cams = list_avf_cameras()
        named = with_names([e.unique_id for e in entries], cams, entries)
        if named != entries:
            try:
                save_ignored(ignored_cameras_path, named)
            except OSError as exc:
                log.warning("could not backfill ignored-camera names (%s)", exc)
        return exposed_names(named, cams)

    def build_camera_config() -> CameraConfig:
        """CameraConfig from env/defaults, merged with any persisted per-role setting overrides.

        Overrides are stored in CameraSpec-field form, so from_dict layers them on top of the
        env-resolved specs -- picked up here the next time a camera is opened / roles refresh."""
        base = CameraConfig.from_env()
        overrides = load_camera_settings(vision_settings_path)
        if not overrides:
            return base
        merged: dict[str, dict[str, Any]] = {}
        for role, spec in (("overview", base.overview), ("science", base.science)):
            merged[role] = {**dataclasses.asdict(spec), **overrides.get(role, {})}
        return CameraConfig.from_dict(merged)

    camera_config = build_camera_config()
    enumerator = device_enumerator or enumerate_devices
    # macOS exposes OpenCV/AVFoundation camera indexes in a different order than browser and USB
    # enumeration. With two identical ELP cameras, opening the apparent science index can therefore
    # wake FaceTime or an iPhone Continuity Camera. Injected sources are deterministic and safe.
    server_science_fallback_blocked = platform.system() == "Darwin" and vision_source is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        controller = Controller(
            poll_interval_s=poll_interval_s,
            print_poll_interval_s=print_poll_interval_s,
            limits=limits or load_limits(root),
        )
        # The recorder tells the controller to poll faster while a run records (finer motion data).
        recorder = Recorder(root, on_active_change=controller.set_fast_poll)
        printer = PrintController(
            controller, min_wait_s=print_min_wait_s, step_timeout_s=print_step_timeout_s
        )
        app.state.auto_log = True
        app.state.auto_run_open = False
        # Browser science-capture client: capture_request is the "capture now" signal (seq ticks per
        # mark); science_client_until is the heartbeat deadline while a client is capturing. On
        # macOS the server index fallback is always blocked because it can select Continuity Camera.
        app.state.capture_request = None
        app.state.capture_seq = 0
        app.state.capture_done_seq = 0  # highest capture_request seq that is stored (or failed)
        app.state.science_client_until = 0.0

        def mark_capture_settled(layer: int | None, stage: str | None) -> None:
            """The current capture (matching layer + stage) was stored, or definitively failed:
            the print may leave the capture pose (control/capture_gate.py)."""
            req = getattr(app.state, "capture_request", None)
            if req is None or req.get("stage") != stage or req.get("layer") != layer:
                return
            app.state.capture_done_seq = max(app.state.capture_done_seq, int(req["seq"]))

        def capture_settled_now() -> bool:
            browser_live = time.monotonic() < getattr(app.state, "science_client_until", 0.0)
            server_can = app.state.vision is not None and not server_science_fallback_blocked
            return capture_settled(
                getattr(app.state, "capture_request", None),
                app.state.capture_done_seq,
                consumer_alive=browser_live or server_can,
            )

        app.state.capture_settled = capture_settled_now
        printer.capture_settled = capture_settled_now
        app.state.mark_capture_settled = mark_capture_settled
        events = EventLog()
        events.add_sink(recorder.event)  # every event also lands in the durable run record

        def _vision_sink(label: str, data: dict[str, Any]) -> None:
            # Indirection so PUT /api/vision/roles can swap app.state.vision to a freshly
            # (re)opened VisionService without ever registering a second EventLog sink.
            stage = label_to_stage(label)
            if stage is not None:
                # Surface a "capture now" signal for the BROWSER (see it on the WS status): the
                # client grabs the still from the assigned science camera (right camera on macOS).
                app.state.capture_seq = getattr(app.state, "capture_seq", 0) + 1
                app.state.capture_request = {
                    "seq": app.state.capture_seq,
                    "layer": data.get("layer"),
                    "cad_layer": data.get("print_layer"),
                    "stage": stage,
                    "server_fallback_blocked": server_science_fallback_blocked,
                }
                # If a browser capture-client is live (recent heartbeat), IT captures — skip the
                # server cv2 grab (which mis-resolves between two identical cameras on macOS).
                if time.monotonic() < getattr(app.state, "science_client_until", 0.0):
                    return
                if server_science_fallback_blocked:
                    log.warning(
                        "science capture skipped for layer %s %s: browser has no usable frame and "
                        "unsafe macOS camera-index fallback is disabled",
                        data.get("layer"),
                        stage,
                    )
                    return
            vision = app.state.vision
            if vision is not None:
                vision.on_event(label, data)

        events.add_sink(_vision_sink)

        # Camera auto-connect + persistent role memory (A7): enumerate -> load the persisted
        # stable_id->role map -> resolve_roles, then auto-open the mapped overview+science
        # sources below (no per-device operator selection on a normal connect). `unresolved_roles`
        # is deliberately stricter than resolve_roles' index fallback -- it only trusts a role
        # whose device a currently-enumerated stable_id is CONFIRMED mapped to -- and is what
        # GET /api/vision/status's roles_resolved/unresolved (and the quick-start wizard) gate
        # on; auto-open itself still uses resolve_roles' best-effort fallback so a fresh machine
        # is never left with no cameras just because roles aren't confirmed yet.
        def refresh_role_resolution() -> dict[str, CameraSpec]:
            try:
                enumerated = enumerator()
            except Exception as exc:  # noqa: BLE001 - enumeration must never block startup
                log.warning("camera enumeration failed (%s); serving without auto-resolve", exc)
                enumerated = []
            # An ignored camera can never hold a role (nor be auto-opened by the index fallback).
            enumerated = drop_ignored_devices(enumerated, load_ignored_cameras())
            mapping = load_role_map(vision_roles_path)
            resolved = resolve_roles(enumerated, mapping, camera_config)
            app.state.vision_enumerated_devices = enumerated
            app.state.vision_role_map = mapping
            app.state.vision_unresolved_roles = unresolved_roles(enumerated, mapping)
            return resolved

        # Vision: a science-camera capture worker fed by capture:* marks off the same EventLog.
        # Guard hardware: an absent/broken camera must never block or crash app startup.
        def open_science(spec: CameraSpec | None) -> None:
            # spec is None when the science role is unresolved (no assignable camera). Open NOTHING
            # then — never fall back to a default index, which would open the built-in/first camera
            # (the 2026-09-16 "FaceTime streamed despite no cameras detected" bug). An injected test
            # source still opens.
            science_uid = load_science_uid()
            if science_uid in load_ignored_cameras():
                science_uid = None  # bound before it was ignored: never capture from it
            # A configured AVFoundation unique id IS a resolution — open by it even when no
            # stable_id spec resolved (that is the whole point of the unattended-by-uid path).
            if spec is None and vision_source is None and not science_uid:
                app.state.vision = None
                app.state.vision_source = None
                return
            if vision_source is not None:
                source: FrameSource = vision_source
            elif science_uid:
                # Apply the science role's capture settings (resolution/fps/FORMAT — e.g. YUY2 for
                # uncompressed/lossless stills) to the server-side unique-id-bound capture.
                s = spec or camera_config.science
                source = AVFoundationFrameSource(
                    science_uid,
                    width=s.width if s else None,
                    height=s.height if s else None,
                    fps=s.fps if s else None,
                    pixel_format=s.pixel_format if s else None,
                )
            else:
                assert spec is not None  # guaranteed by the early return above
                source = UvcFrameSource(
                    spec.index, spec.width, spec.height, spec.effective_backend()
                )
            vision_svc = VisionService(
                source=source,
                run_dir_provider=lambda: recorder.current_run_dir,
                calibration=load_calibration(vision_calibration_path),
                camera_role="science",
                flat_field_path=flat_field_path,
            )
            vision_svc.on_settled = lambda layer, stage, _ok: mark_capture_settled(layer, stage)
            try:
                vision_svc.start()
                app.state.vision = vision_svc
            except Exception as exc:  # noqa: BLE001 - a missing/broken camera must not block startup
                log.warning("vision service start failed (%s); serving without capture", exc)
                app.state.vision = None
            app.state.vision_source = source

        # Overview: a separate OVERVIEW camera for the live-view stream, distinct from the
        # science capture source above. Shared across stream clients via one OverviewStreamer
        # grabber thread — never falls back to the science source (that capture is owned by the
        # vision worker; a second reader racing its cv2.VideoCapture.read() is the I1 hazard).
        # Camera-on-demand: the streamer is only CONSTRUCTED here — it does not open the device.
        # The overview camera is opened lazily on the first stream viewer and released when the
        # last viewer disconnects (see OverviewStreamer), so it is never held open at idle. A
        # broken/absent camera therefore surfaces at stream time (503), never blocking startup.
        def open_overview(spec: CameraSpec | None) -> None:
            app.state.overview_source = None
            app.state.overview_streamer = None
            # spec is None when the overview role is unresolved (no assignable camera). Build
            # NOTHING then — never fall back to a default index, which would stream the built-in /
            # first camera (the 2026-09-16 "FaceTime in the overview panel despite no cameras
            # detected" bug). An injected test source still opens.
            if spec is None and overview_source is None:
                return
            # Hot-plug reconnect: on sustained grab failure the streamer rebuilds its source via
            # this factory, which RE-RESOLVES the overview camera's device index (the OS can hand
            # out a different index on replug) — so unplug/replug recovers the live feed by itself.
            def make_overview_source() -> FrameSource:
                resolved = refresh_role_resolution()
                ov = resolved.get("overview")
                if ov is None:
                    raise RuntimeError("overview camera not detected")
                return UvcFrameSource(ov.index, ov.width, ov.height, ov.effective_backend())

            try:
                factory = None if overview_source is not None else make_overview_source
                if overview_source is not None:
                    ov_source: FrameSource = overview_source
                else:
                    assert spec is not None  # guaranteed by the early return above
                    ov_source = UvcFrameSource(
                        spec.index, spec.width, spec.height, spec.effective_backend()
                    )
                app.state.overview_source = ov_source
                app.state.overview_streamer = OverviewStreamer(ov_source, source_factory=factory)
            except Exception as exc:  # noqa: BLE001 - constructing must never block startup
                log.warning("overview streamer setup failed (%s); serving without overview", exc)

        app.state.vision_refresh_role_resolution = refresh_role_resolution
        app.state.vision_open_science = open_science
        app.state.vision_open_overview = open_overview

        resolved = refresh_role_resolution()
        open_science(resolved.get("science"))
        open_overview(resolved.get("overview"))

        def on_print_event(label: str, data: dict[str, Any]) -> None:
            events.append(label, data)
            if label == "layer_completed":
                recorder.record_layer(data)
            if label in ("print_done", "print_aborted", "print_fault") and app.state.auto_run_open:
                app.state.auto_run_open = False
                recorder.stop()

        printer.on_event = on_print_event
        last_state = {"v": "disconnected"}

        def on_controller_state(snap: dict[str, Any]) -> None:
            if snap["state"] != last_state["v"]:
                last_state["v"] = snap["state"]
                if snap["state"] == "fault":
                    events.append("fault", {"reasons": snap["fault_reasons"]})

        # Persist the referenced-axis set + positions so reference survives a software reconnect
        # (guarded until restore has run so it never clobbers the saved seed; throttled for disk).
        ref_persist: dict[str, Any] = {"axes": None, "pos": {}}

        def persist_reference(snap: dict[str, Any]) -> None:
            if not getattr(app.state, "reference_restored", False):
                return
            tel = snap.get("telemetry")
            if not tel:
                return
            axes = {int(k) for k, v in (tel.get("referenced") or {}).items() if v}
            positions = {int(k): float(v) for k, v in tel["positions"].items()}
            prev_pos: dict[int, float] = ref_persist["pos"]
            # Save whenever the referenced set changes, or a referenced axis moved beyond the match
            # tolerance — so the saved positions stay within tol of reality and a reconnect matches.
            moved = any(
                abs(positions.get(a, 0.0) - prev_pos.get(a, 1e9)) > REFERENCE_MATCH_TOL_MM
                for a in axes
            )
            if axes != ref_persist["axes"] or moved:
                try:
                    save_reference(root, axes, positions)
                except OSError as exc:
                    log.warning("reference persist failed: %s", exc)
                ref_persist["axes"], ref_persist["pos"] = axes, positions

        # Order matters: the print controller ticks first so the recorder logs it.
        controller.add_listener(printer.tick)
        controller.add_listener(on_controller_state)
        controller.add_listener(recorder.record)
        controller.add_listener(persist_reference)
        app.state.events = events
        app.state.controller, app.state.recorder, app.state.printer = controller, recorder, printer
        # Meteor Remote API: one owner per operator (downlink events must be acked by exactly one
        # client). Connects lazily, so the operator still boots when MetPrint isn't running yet.
        app.state.meteor = None
        app.state.meteor_health = None
        app.state.unblocker = None
        app.state.encoder_sampler = None
        app.state.meteor_cfg_path = None
        mclient = meteor_client or (
            MeteorClient(meteor_host, meteor_port, meteor_downlink_port) if meteor_host else None
        )
        meteor_cfg_local = mclient is None or mclient.host.lower() in LOCAL_HOSTS
        # Whether this machine's Meteor cfg is the one the heads use (see _meteor_head_config).
        app.state.meteor_cfg_local = meteor_cfg_local
        if mclient is not None:
            # The cfg is read from THIS machine (registry / $VPI_METEOR_CFG), so only when Meteor
            # runs here, or one is named explicitly. Another PC's own Meteor install would be the
            # wrong cfg for a remote Meteor host.
            _cfgp = resolve_cfg_path(meteor_cfg) if (meteor_cfg or meteor_cfg_local) else None
            _base_hz = MeteorCfg.load(_cfgp).summary().get("tickle_freq_hz") if _cfgp else None
            meteor_svc = MeteorService(
                mclient,
                snapshot_fn=controller.snapshot,
                plan_fn=lambda: printer.plan or app.state.print_settings,
                job_fn=lambda: app.state.job,
                base_freq_hz=int(_base_hz) if _base_hz else None,
                path_map=parse_path_map(meteor_path_map),
                hotfolder_roots_fn=lambda: list(jobs.roots),
            )
            printer.meteor_exec = meteor_svc.run_step
            printer.meteor_abort = meteor_svc.abort

            def record_swaths(cad_layer: int, data: dict[str, Any]) -> None:
                run_dir = recorder.current_run_dir
                if run_dir is None:
                    return
                folder = Path(run_dir) / "meteor"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f"swaths_cad_{int(cad_layer):04d}.json").write_text(json.dumps(
                    {"cad_layer": cad_layer, "t": time.time(), **data}, default=str))

            meteor_svc.swath_sink = record_swaths
            # Idle auto-spit: never while a print runs or is paused (the print spits on its own
            # schedule); the setting is kept next to the other Meteor settings.
            meteor_svc.print_active_fn = lambda: printer.state in (PrintState.RUNNING,
                                                                    PrintState.PAUSED)
            meteor_svc.hold_spits_fn = lambda: printer.maintenance is not None
            meteor_svc.load_auto_spit(root / ".meteor_auto_spit.json")
            meteor_svc.start_auto_spit()
            app.state.meteor = meteor_svc
            app.state.unblocker = Unblocker(
                meteor_svc, restore_path=root / ".unblocker_restore.json",
                cap_fn=lambda pcc, hdc, offsets: _drive_cap(pcc, hdc, offsets))
            # Head temperatures, PrintEngine errors -> pause rules, head-power watchdog.
            def rule_pause(reason: str) -> None:
                printer.pause()  # the VPI print: motion stops at the next safe point too
                events.append("print_pause_rule", {"reason": reason})

            app.state.meteor_health = MeteorHealth(
                mclient,
                connect_fn=meteor_svc.ensure_connected,
                print_running_fn=lambda: printer.state == PrintState.RUNNING,
                pause_fn=rule_pause,
                event_fn=events.append,
                settings_path=root / ".meteor_health.json",
            )
            app.state.meteor_health.start()
            _health = app.state.meteor_health
            meteor_svc.head_temps_fn = lambda: dict(_health.latest)  # logged per jet pass
            app.state.meteor_safety = MeteorSafety(
                mclient,
                connect_fn=meteor_svc.ensure_connected,
                heads_fn=lambda: _health.heads,
                abort_fn=meteor_svc.abort,
                event_fn=events.append,
                settings_path=root / ".meteor_safety.json",
            )
            app.state.meteor_outputs = MeteorOutputs(
                mclient,
                connect_fn=meteor_svc.ensure_connected,
                print_running_fn=lambda: printer.state
                in (PrintState.RUNNING, PrintState.PAUSED),
                cleaning_fn=lambda: meteor_svc.clean_running,
                event_fn=events.append,
                settings_path=root / ".meteor_outputs.json",
            )
            app.state.meteor_outputs.start()
            app.state.meteor_cfg_path = _cfgp
            # Meteor's encoder beside the printhead gantry, 50 Hz: the live view and each run's
            # meteor/encoder.csv. Reads only, and only while the operator is connected to Meteor.
            app.state.encoder_sampler = EncoderSampler(
                mclient.encoder,
                ready=lambda: meteor_svc.connected,
                gantry=lambda: gantry_from_snapshot(controller.snapshot()),
                run_dir=lambda: recorder.current_run_dir,
                calibration=lambda: encoder_cal.load(root / ".calibrations"),
            )
            app.state.encoder_sampler.start()
        app.state.print_settings = load_print_settings(root, controller.limits)
        app.state.priming = load_priming(root, controller.limits)
        app.state.primed = load_primed(root)
        app.state.experiments_root = root
        app.state.jobs = jobs  # the live JobStore, so /api/config/paths can re-point it
        # Surface how jobs/runs roots were resolved so the UI can shout when either fell back to an
        # empty install-local folder (the recurring wrong-directory bug), not fail silently.
        app.state.paths_info = {
            "jobs_root": str(_jobs_resolved.path),
            "jobs_root_source": _jobs_resolved.source,
            "jobs_root_is_fallback": _jobs_resolved.is_fallback,
            "experiments_root": str(root),
            "experiments_root_source": _exp.source,
            "experiments_root_is_fallback": _exp.is_fallback,
            "config_path": str(config_path()),
        }
        app.state.reference_restored = False
        app.state.job = None
        # Guided calibration-capture session (A6b): the active board + accumulated detections.
        app.state.calib_session_spec = None
        app.state.calib_session_views = []
        app.state.calib_session_image_size = None
        app.state.calib_session_cov = []
        app.state.backend = "none"
        app.state.default_heater_io = heater_io or DEFAULT_HEATER_IO
        app.state.axis_motion = _fresh_axis_motion()
        if backend != "none":
            try:
                _attach(app, backend, ip, heater_io)
            except Exception as exc:  # noqa: BLE001 - device may be absent; serve anyway
                log.warning("boot attach failed (%s); serving idle", exc)
        try:
            remote.autostart()
        except Exception as exc:  # noqa: BLE001 - never block boot
            log.warning("remote access autostart failed: %s", exc)
        shared_stop = threading.Event()
        if shared_sync is not None:
            def _shared_loop() -> None:
                while not shared_stop.wait(SHARED_SYNC_INTERVAL_S):
                    try:
                        shared_tick()
                    except Exception as exc:  # noqa: BLE001 - keep syncing; log and retry
                        log.warning("shared settings sync failed: %s", exc)
            threading.Thread(target=_shared_loop, name="shared-settings", daemon=True).start()
        try:  # preload the shared waveform library into free Meteor slots (lab 2026-12-17)
            _install_waveform_library()
        except Exception as exc:  # noqa: BLE001 - never block boot
            log.warning("waveform library preload failed: %s", exc)
        try:
            yield
        finally:
            shared_stop.set()
            remote.tunnel.stop()
            if app.state.vision is not None:
                app.state.vision.stop()
            if app.state.overview_streamer is not None:
                app.state.overview_streamer.stop()
            if app.state.overview_source is not None:
                app.state.overview_source.close()
            recorder.stop()
            controller.stop()
            if getattr(app.state, "meteor_outputs", None) is not None:
                app.state.meteor_outputs.stop()  # rule outputs off; manual ones are left alone
            if getattr(app.state, "encoder_sampler", None) is not None:
                app.state.encoder_sampler.stop()
            if app.state.meteor_health is not None:
                app.state.meteor_health.stop()  # disarms the watchdog: a restart keeps heads on
            if getattr(app.state, "meteor", None) is not None:
                app.state.meteor.stop_auto_spit()
            if app.state.meteor is not None:
                app.state.meteor.client.close()

    app = FastAPI(title="Vention Printer Interface", version=__version__, lifespan=lifespan)
    install_cross_origin_policy(app, site_origin=site_origin)

    @app.middleware("http")
    async def _no_cache_html(request: Request, call_next: Any) -> Any:
        resp = await call_next(request)
        if "text/html" in resp.headers.get("content-type", ""):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def ctrl() -> Controller:
        return app.state.controller  # type: ignore[no-any-return]

    def rec() -> Recorder:
        return app.state.recorder  # type: ignore[no-any-return]

    def printer() -> PrintController:
        return app.state.printer  # type: ignore[no-any-return]

    def vision_service() -> VisionService | None:
        return app.state.vision  # type: ignore[no-any-return]

    def overview_src() -> FrameSource | None:
        return app.state.overview_source  # type: ignore[no-any-return]

    def overview_streamer() -> OverviewStreamer | None:
        return app.state.overview_streamer  # type: ignore[no-any-return]

    def ev(label: str, data: dict[str, Any] | None = None) -> None:
        app.state.events.append(label, data)

    def job_payload() -> dict[str, Any] | None:
        job: JobInfo | None = app.state.job
        if job is None:
            return None
        snap = printer().snapshot()
        current = snap["layer"] if snap["state"] != "idle" and snap["phase"] == "printing" else 0
        return {**job.to_dict(), "current_layer": current}

    def print_settings_payload() -> dict[str, Any]:
        plan: PrintSettings = app.state.print_settings
        ex = exposure(
            layer_mm=plan.printing.layer_thickness_mm,
            area_mm2=plan.part_area_mm2,
            carbon_wt=plan.target_carbon_wt,
            powder_density_g_cm3=plan.powder_density_g_cm3,
            ink_carbon_wt=plan.ink_carbon_wt,
            ipa_dhvap_j_g=plan.ipa_dhvap_j_g,
            section_power_w=plan.heater_section_power_w,
            passes=plan.n_jet_passes,
        )
        pass_len = plan.printhead_end_mm - plan.printhead_home_mm
        return {
            "plan": plan.to_dict(),
            "validation": plan.validate(ctrl().limits),
            "n_steps": len(compile_print(plan)),
            "estimated_duration_s": estimate_duration_s(plan, print_min_wait_s),
            # The exact wait floor this operator runs with, so the UI's live estimate uses the SAME
            # constant as this payload (and as the real print) — deterministic, not a guessed 0.5.
            "min_wait_s": print_min_wait_s,
            "total_layers": plan.total_layers,
            "total_thickness_mm": plan.total_thickness_mm,
            # Feed powder the print itself consumes (feed/layer x layers). The priming depth must
            # exceed this (plus the thick precoats' feed) or the powder runs out mid-print.
            "feed_demand_mm": print_feed_demand_mm(plan),
            "exposure": {
                "energy_j": ex.energy_j,
                "time_s": ex.time_s,
                "sweep_speed_mm_s": round(ex.sweep_speed_mm_s(pass_len), 2),
            },
            "bounds": HARD_BOUNDS,
            "limits": ctrl().limits.to_dict(),
        }

    def priming_payload() -> dict[str, Any]:
        s: PrimingSettings = app.state.priming
        steps = compile_priming_setup(s, ctrl().limits, app.state.print_settings)
        return {
            "settings": s.to_dict(),
            "validation": s.validate(ctrl().limits),
            "n_steps": len(steps),
            "n_thick_precoats": s.n_thick_precoats,
            "limits": ctrl().limits.to_dict(),
        }

    def status_payload() -> dict[str, Any]:
        c, rc = ctrl(), rec()
        snap = c.snapshot()
        return {
            "device": snap.pop("device"),
            "controller": snap,
            "axis_motion": {str(k): v for k, v in app.state.axis_motion.items()},
            "print": printer().snapshot(),
            "job": job_payload(),
            "auto_log": app.state.auto_log,
            "events": app.state.events.recent(50),
            "recording": {
                "active": rc.active is not None,
                "run": rc.active.name if rc.active else None,
            },
            # "capture now" signal for the browser science-capture client: seq ticks on each capture
            # mark so the client grabs the assigned science camera + POSTs. None until first mark.
            "capture_request": getattr(app.state, "capture_request", None),
        }

    def guarded(fn: Callable[..., Any], *args: Any) -> Any:
        try:
            return fn(*args)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    def check_axis(axis: int) -> None:
        if axis not in (1, 2, 3, 4):
            raise HTTPException(400, "axis must be 1..4")

    # ---- identity / status ------------------------------------------------------------------
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "version": __version__,
            # The operator's git commit: shown in the status bar so an update is visible even
            # when the hand-bumped version is unchanged. None when not running from a checkout.
            "build": operator_build(),
            "api_version": API_VERSION,
            "backend": app.state.backend,
            "platform": platform.platform(),
            # Where jobs + runs are resolved from, and whether either fell back to an empty
            # install-local folder — the UI shows a loud banner when a fallback is in effect.
            "paths": getattr(app.state, "paths_info", None),
        }

    @app.get("/api/config/paths")
    def get_config_paths() -> dict[str, Any]:
        return getattr(app.state, "paths_info", None) or {}

    @app.put("/api/config/paths")
    def put_config_paths(body: dict[str, Any]) -> dict[str, Any]:
        """Persist the jobs/experiments roots to the install-independent config
        (~/.config/.../paths.json) so they survive reinstalls. Jobs re-point live; the experiments
        (runs) root needs an operator restart to take effect (reported in ``restart_required``)."""
        jr = body.get("jobs_root")
        er = body.get("experiments_root")
        for label, val in (("jobs_root", jr), ("experiments_root", er)):
            if val is not None and (not isinstance(val, str) or not val.strip()):
                raise HTTPException(400, f"{label} must be a non-empty string or null")
            if isinstance(val, str) and val.strip() and not Path(val).is_dir():
                raise HTTPException(400, f"{label} does not exist or is not a directory: {val}")
        cfg = PathsConfig(
            jobs_root=Path(jr) if isinstance(jr, str) and jr.strip() else None,
            experiments_root=Path(er) if isinstance(er, str) and er.strip() else None,
        )
        save_persistent_paths(cfg)
        restart_required = False
        if cfg.jobs_root is not None:  # re-point the live JobStore so jobs appear without a restart
            jobs.roots = [cfg.jobs_root]
            info = getattr(app.state, "paths_info", {}) or {}
            info.update({"jobs_root": str(cfg.jobs_root), "jobs_root_source": "config",
                         "jobs_root_is_fallback": False})
            app.state.paths_info = info
        if cfg.experiments_root is not None and cfg.experiments_root != app.state.experiments_root:
            restart_required = True
        info = getattr(app.state, "paths_info", {}) or {}
        return {**info, "restart_required": restart_required}

    @app.get("/api/config/timing")
    def get_config_timing() -> dict[str, Any]:
        return {
            "print_min_wait_s": printer().min_wait_s,
            "print_poll_interval_s": ctrl().print_poll_interval_s,
            "defaults": {"print_min_wait_s": 0.25, "print_poll_interval_s": 0.2},
        }

    @app.put("/api/config/timing")
    def put_config_timing(body: dict[str, Any]) -> dict[str, Any]:
        """Live-tune + persist the print-pacing knobs. ``print_min_wait_s`` is the per-step floor;
        ``print_poll_interval_s`` is the controller poll during a print. Applies IMMEDIATELY (no
        restart — read each tick) and writes the install-independent config so it survives
        restarts. Tighter = faster inter-move pacing; too tight risks advancing before a move
        settles, so values are range-checked."""

        def _num(label: str, v: Any, lo: float, hi: float) -> float | None:
            if v is None:
                return None
            if not isinstance(v, int | float) or not (lo <= float(v) <= hi):
                raise HTTPException(400, f"{label} must be a number in [{lo}, {hi}]")
            return float(v)

        mw = _num("print_min_wait_s", body.get("print_min_wait_s"), 0.0, 5.0)
        pp = _num("print_poll_interval_s", body.get("print_poll_interval_s"), 0.02, 1.0)
        if mw is not None:
            printer().min_wait_s = mw
        if pp is not None:
            ctrl().print_poll_interval_s = pp
        save_timing(TimingConfig(print_min_wait_s=printer().min_wait_s,
                                 print_poll_interval_s=ctrl().print_poll_interval_s))
        ev("print_timing_set", {"print_min_wait_s": printer().min_wait_s,
                                "print_poll_interval_s": ctrl().print_poll_interval_s})
        return get_config_timing()

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return status_payload()

    @app.get("/api/discovery")
    def discovery() -> dict[str, Any]:
        cands: list[dict[str, Any]] = [
            {"backend": "simulated", "ip": None, "label": "simulator", "reachable": True}
        ]
        for label, cand_ip in (("ethernet", r.DEFAULT_IP_ETHERNET), ("usb", r.DEFAULT_IP_USB)):
            cands.append(
                {
                    "backend": "machinemotion",
                    "ip": cand_ip,
                    "label": label,
                    "reachable": _tcp_open(cand_ip, r.HTTP_PORT),
                }
            )
        return {"candidates": cands, "connected": {"backend": app.state.backend}}

    # ---- connection -------------------------------------------------------------------------
    @app.post("/api/connect")
    def connect(body: ConnectBody) -> dict[str, Any]:
        known = registered_transports()
        if body.backend not in known:
            raise HTTPException(400, f"unknown backend {body.backend!r}; known: {known}")
        try:
            _attach(app, body.backend, body.ip, body.heater_io)
        except Exception as exc:  # noqa: BLE001 - surface any connect failure as 503
            ev("connect_failed", {"backend": body.backend, "error": str(exc)})
            raise HTTPException(503, f"could not connect: {exc}") from exc
        ev("connected", {"backend": body.backend, "ip": body.ip})
        return status_payload()

    @app.post("/api/disconnect")
    def disconnect() -> dict[str, Any]:
        printer().abort("disconnect")
        ev("disconnected")
        rec().stop()
        ctrl().detach_device()
        app.state.backend = "none"
        return status_payload()

    @app.post("/api/arm")
    def arm() -> dict[str, Any]:
        guarded(ctrl().arm)
        ev("armed")
        return status_payload()

    @app.post("/api/disarm")
    def disarm() -> dict[str, Any]:
        printer().abort("disarm")
        ctrl().disarm()
        ev("disarmed")
        return status_payload()

    @app.post("/api/reference/current")
    def reference_current() -> dict[str, Any]:
        # Operator asserts the machine kept power and the reported positions are real: reference
        # every axis at its current position WITHOUT homing. The UI gates this behind a confirm.
        axes = guarded(ctrl().reference_current)
        ev("referenced_current", {"axes": sorted(axes)})
        return status_payload()

    @app.post("/api/operator/restart")
    def operator_restart() -> dict[str, Any]:
        """Re-launch the operator process in place (same command line). Refused while a print is
        RUNNING or PAUSED so an in-progress build is never dropped. The current process replaces
        itself a moment after this response is sent, so the browser reconnects after a beat."""
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a print is running; abort it before restarting the operator")
        ev("operator_restart")
        schedule_operator_restart()
        return {"ok": True, "restarting_in_s": OPERATOR_RESTART_DELAY_S}

    @app.post("/api/estop")
    def estop() -> Any:
        # Opt-in: also blank, abort and power off the printheads. Started first and on its own
        # thread so the gantry stop below is never delayed by Meteor.
        safety = getattr(app.state, "meteor_safety", None)
        if safety is not None and safety.settings.estop_stops_head:
            threading.Thread(target=safety.on_estop, name="estop-meteor", daemon=True).start()
        result = ctrl().estop()
        ev("estop", result)
        if not result["ok"]:
            # Never a false green: the operator must know which safe action did not reach the
            # controller (review C3).
            return JSONResponse(result, status_code=502)
        return result

    @app.post("/api/estop/release")
    def estop_release() -> dict[str, Any]:
        guarded(ctrl().estop_release)
        ev("estop_released")
        return status_payload()

    @app.post("/api/estop/reset-drives")
    def estop_reset_drives() -> dict[str, Any]:
        """Re-energize the drives in software after the e-stop is PHYSICALLY released (does not
        release the e-stop, which is physical-only)."""
        guarded(ctrl().reset_drives)
        ev("drives_reset")
        return status_payload()

    @app.post("/api/clear-fault")
    def clear_fault() -> dict[str, Any]:
        guarded(ctrl().clear_fault)
        ev("fault_cleared")
        return status_payload()

    # ---- motion -----------------------------------------------------------------------------
    def axes_unlocked() -> None:
        """Nozzle maintenance (Matt 2026-12-17): hands are at the head, so no manual motion until
        DONE / RESUME ends it. STOP is never blocked."""
        if printer().maintenance is not None:
            raise HTTPException(409, "nozzle maintenance: the axes are locked — press DONE "
                                     "(or RESUME for a print) first")
        if unblocking():
            raise HTTPException(409, "the unblocker is running: the axes are locked until it "
                                     "ends (STOP ends it after the current burst)")

    @app.post("/api/motion/home")
    def home(body: HomeBody) -> dict[str, Any]:
        axes_unlocked()
        if body.axes:
            for a in body.axes:
                check_axis(a)
                guarded(ctrl().home, a)
        else:
            guarded(ctrl().home_all)
        ev("home", {"axes": body.axes or "all"})
        return status_payload()

    @app.post("/api/motion/move")
    def move(body: MoveBody) -> dict[str, Any]:
        axes_unlocked()
        fn = ctrl().move_absolute if body.mode == "abs" else ctrl().move_relative
        applied = guarded(fn, body.axis, body.mm)
        out = {"axis": body.axis, "mode": body.mode, "requested_mm": body.mm, "applied_mm": applied}
        ev("move", out)
        return out

    @app.post("/api/motion/stop")
    def stop(body: StopBody) -> dict[str, Any]:
        guarded(ctrl().stop_all)
        ev("stop", {"axes": body.axes or "all"})
        return status_payload()

    # ---- piston backlash calibration --------------------------------------------------------
    def backlash_routine() -> BacklashRoutine | None:
        return getattr(app.state, "backlash_routine", None)

    def piston_max_mm(axis: int) -> float:
        plan: PrintSettings = app.state.print_settings
        return plan.build_piston_max_mm if axis == 1 else plan.feed_piston_max_mm

    @app.post("/api/motion/backlash/session")
    def backlash_start(body: BacklashStartBody) -> dict[str, Any]:
        axes_unlocked()
        running = backlash_routine()
        if running is not None and running.snapshot()["state"] == "running":
            raise HTTPException(409, "a backlash calibration is already running")
        print_running = printer().state in (PrintState.RUNNING, PrintState.PAUSED)
        snap = ctrl().snapshot()
        problems = preflight_problems(snap, body.axis, print_running)
        if problems:
            raise HTTPException(409, "cannot calibrate backlash: " + "; ".join(problems))
        max_mm = piston_max_mm(body.axis)
        positions = body.positions or default_positions(max_mm)
        if body.verify:  # perturbed re-measure: probe the gaps BETWEEN the default depths
            midpoints = perturbed_positions(positions)
            positions = midpoints or positions
        try:
            validate_probe(max_mm, positions, body.d_mm)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        pos = ((snap.get("telemetry") or {}).get("positions") or {}).get(str(body.axis))
        if pos is None:
            raise HTTPException(409, f"no position reported for axis {body.axis} yet")
        start_mm = float(pos)
        def _persist_cal(result: BacklashResult) -> None:
            save_backlash(root / ".calibrations", dataclasses.asdict(result))

        routine = BacklashRoutine(
            ControllerMover(ctrl()), body.axis, positions, body.d_mm, body.reps,
            return_to_mm=start_mm, on_done=_persist_cal,
        )
        app.state.backlash_routine = routine
        routine.start_thread()
        ev("backlash_cal_start", {"axis": body.axis, "positions": positions, "d_mm": body.d_mm})
        return routine.snapshot()

    @app.get("/api/motion/backlash/session")
    def backlash_status() -> dict[str, Any]:
        routine = backlash_routine()
        if routine is None:
            return {"state": "idle", "axis": None, "progress": {"done": 0, "total": 0},
                    "current_ref_mm": None, "result": None, "error": None}
        return routine.snapshot()

    @app.post("/api/motion/backlash/cancel")
    def backlash_cancel() -> dict[str, Any]:
        routine = backlash_routine()
        if routine is None:
            raise HTTPException(409, "no backlash calibration to cancel")
        routine.cancel()
        ev("backlash_cal_cancel", {})
        return routine.snapshot()

    @app.post("/api/motion/backlash/apply")
    def backlash_apply(body: BacklashApplyBody) -> dict[str, Any]:
        routine = backlash_routine()
        snap = routine.snapshot() if routine is not None else None
        if snap is None or snap["state"] != "done" or snap["result"] is None:
            raise HTTPException(409, "no completed backlash measurement to apply")
        if snap["result"]["axis"] != body.axis:
            raise HTTPException(409, f"last measurement was for axis {snap['result']['axis']}")
        field = "build_backlash_mm" if body.axis == 1 else "feed_backlash_mm"
        recommended = float(snap["result"]["recommended_mm"])
        current = app.state.print_settings.to_dict()
        current[field] = recommended
        app.state.print_settings = PrintSettings.bounded(current, ctrl().limits)
        save_print_settings(root, app.state.print_settings)
        ev("backlash_cal_apply", {"axis": body.axis, field: recommended})
        return print_settings_payload()

    @app.get("/api/motion/backlash/history")
    def backlash_history() -> dict[str, Any]:
        """Saved backlash cals (newest first) — persisted under the experiments root, so past sweeps
        survive a restart and stay reviewable/exportable."""
        return {"calibrations": list_backlash(root / ".calibrations")}

    @app.get("/api/motion/backlash/history/{rec_id}")
    def backlash_history_record(rec_id: str) -> dict[str, Any]:
        record = load_backlash(root / ".calibrations", rec_id)
        if record is None:
            raise HTTPException(404, "no such calibration")
        return record

    # ---- seaborn figure exports (optional `plots` extra) -------------------------------------
    def _plot_response(data: bytes, fmt: str, stem: str) -> Response:
        return Response(
            content=data,
            media_type=plotting.FORMAT_CONTENT_TYPE[fmt],
            headers={"Content-Disposition": f'attachment; filename="{stem}.{fmt}"'},
        )

    def _check_plot_fmt(fmt: str) -> None:
        """503 if the extra is absent, 400 if the requested format is unsupported."""
        if not plotting.plots_available():
            raise HTTPException(503, "plot export needs the 'plots' extra (uv sync --extra plots)")
        if fmt not in plotting.FORMAT_CONTENT_TYPE:
            raise HTTPException(400, f"unsupported format {fmt!r} (png | pdf)")

    @app.get("/api/plots/backlash.{fmt}")
    def plot_backlash(fmt: str) -> Response:
        """Backlash-per-depth strip plot for the live/last session — completed result if present,
        otherwise the in-progress partial positions. 404 when no measurements exist yet."""
        _check_plot_fmt(fmt)
        routine = backlash_routine()
        snap = routine.snapshot() if routine is not None else None
        result = (snap or {}).get("result")
        if result and result.get("positions"):
            positions = result["positions"]
            recommended = result.get("recommended_mm")
        elif snap and snap.get("partial_positions"):
            positions = snap["partial_positions"]
            recommended = None
        else:
            raise HTTPException(404, "no backlash measurements to plot yet")
        data = plotting.render_backlash(positions, recommended, fmt=fmt)
        return _plot_response(data, fmt, "backlash")

    @app.get("/api/plots/layer-accuracy/{run}.{fmt}")
    def plot_layer_accuracy(run: str, fmt: str) -> Response:
        """Cumulative commanded-vs-actual build height for one run's ``layer_accuracy.csv``."""
        _check_plot_fmt(fmt)
        run_dir = _run_dir_404(run)
        csv_path = run_dir / "layer_accuracy.csv"
        if not csv_path.exists():
            raise HTTPException(404, "run has no layer_accuracy.csv")
        with csv_path.open(newline="") as f:
            rows = list(csv.DictReader(f))
        data = plotting.render_layer_accuracy(rows, fmt=fmt)
        return _plot_response(data, fmt, f"{run}_layer_accuracy")

    @app.post("/api/plots/validation.{fmt}")
    def plot_validation(fmt: str, body: PlotValidationBody) -> Response:
        """Histogram of world-space scale residuals (mm) vs the ±target acceptance line. The
        residuals come from the just-run validation (client-held), so this is a POST."""
        _check_plot_fmt(fmt)
        data = plotting.render_validation(body.residuals_mm, body.target_mm, fmt=fmt)
        return _plot_response(data, fmt, "scale_validation")

    @app.post("/api/plots/sweep.{fmt}")
    def plot_sweep(fmt: str, body: PlotSweepBody) -> Response:
        """Piston hysteresis (deviation vs commanded, up vs down) from posted piston-sweep rows."""
        _check_plot_fmt(fmt)
        data = plotting.render_sweep(body.rows, fmt=fmt)
        return _plot_response(data, fmt, "piston_sweep")

    @app.get("/api/axes/{axis}/motion")
    def axis_motion(axis: int) -> dict[str, Any]:
        check_axis(axis)
        return {
            **app.state.axis_motion[axis],
            "bounds": {
                "max_speed": HARD_BOUNDS["max_speed"][axis],
                "max_accel": HARD_BOUNDS["max_accel"][axis],
            },
            "limit_speed": ctrl().limits.max_speed[axis],
            "limit_accel": ctrl().limits.max_accel[axis],
        }

    @app.put("/api/axes/{axis}/motion")
    def set_axis_motion(axis: int, body: AxisMotionBody) -> dict[str, Any]:
        check_axis(axis)
        if body.max_speed is not None:
            applied = guarded(ctrl().set_max_speed, axis, body.max_speed)
            app.state.axis_motion[axis]["max_speed"] = applied
        if body.max_accel is not None:
            applied = guarded(ctrl().set_max_accel, axis, body.max_accel)
            app.state.axis_motion[axis]["max_accel"] = applied
        return axis_motion(axis)

    # ---- shared settings (spec 2026-12-15) ---------------------------------------------------
    # One lock for the sync thread, every handler that saves a synced setting, and print/priming
    # start: a print can't start mid-sync (no other computer's limits applied to a just-started
    # print), and a save can't be overwritten by a pull computed before it.
    settings_lock = threading.RLock()

    def _settings_locked(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*a: Any, **k: Any) -> Any:
            with settings_lock:
                return fn(*a, **k)
        return wrapper

    @_settings_locked
    def shared_tick() -> dict[str, list[str]]:
        """One sync: push local changes, adopt other computers' (never mid-print/macro), and
        reload each adopted item through the same bounded loaders as startup."""
        if shared_sync is None:
            return {"pushed": [], "pulled": [], "deferred": [], "conflicts": []}
        busy = printer().state in (PrintState.RUNNING, PrintState.PAUSED)
        rep = shared_sync.sync(busy=busy)
        for item in rep.pulled:
            if item == "print_settings":
                app.state.print_settings = load_print_settings(root, ctrl().limits)
            elif item == "priming":
                app.state.priming = load_priming(root, ctrl().limits)
            elif item == "limits":
                ctrl().set_limits(load_limits(root))
            elif item == "vision_calibration" and app.state.vision is not None:
                app.state.vision.set_calibration(load_calibration(vision_calibration_path))
        if rep.pulled or rep.conflicts:
            ev("shared_settings_pulled", {"items": rep.pulled, "conflicts": rep.conflicts})
        return {"pushed": rep.pushed, "pulled": rep.pulled, "deferred": rep.deferred,
                "conflicts": rep.conflicts}

    @app.get("/api/shared-settings")
    def get_shared_settings() -> dict[str, Any]:
        if shared_sync is None:
            return {"enabled": False, "folder": None, "machine": socket.gethostname(),
                    "items": {}}
        return {"enabled": True, "folder": str(shared_dir), "machine": shared_sync.machine,
                "items": shared_sync.status()}

    @app.post("/api/shared-settings/sync")
    def post_shared_sync() -> dict[str, list[str]]:
        out: dict[str, list[str]] = shared_tick()
        return out

    # Camera settings (resolution, fps, manual controls per role) live on the operator so every
    # computer's browser gets the same ones (and the shared folder carries them). No camera ids.
    camera_settings_path = root / ".camera_settings.json"

    def _read_camera_settings() -> dict[str, Any]:
        try:
            data = json.loads(camera_settings_path.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @app.get("/api/camera-settings")
    def get_camera_settings() -> dict[str, Any]:
        return _read_camera_settings()

    @app.put("/api/camera-settings")
    @_settings_locked
    def put_camera_settings(body: BrowserCameraSettingsBody) -> dict[str, Any]:
        data = _read_camera_settings()
        for role in ("overview", "science"):
            v = getattr(body, role)
            if v is not None:
                d = v.model_dump()
                fr = d["frameRate"]
                d["frameRate"] = int(fr) if float(fr).is_integer() else fr
                data[role] = d
        tmp = camera_settings_path.with_name(camera_settings_path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp, camera_settings_path)
        return data

    # ---- limits -----------------------------------------------------------------------------
    @app.get("/api/safety-limits")
    def get_limits() -> dict[str, Any]:
        return {**ctrl().limits.to_dict(), "bounds": HARD_BOUNDS}

    @app.put("/api/safety-limits")
    @_settings_locked
    def put_limits(body: LimitsBody) -> dict[str, Any]:
        current = ctrl().limits.to_dict()
        for key, value in body.model_dump().items():
            if value is None:
                continue
            if isinstance(value, dict):
                current[key] = {**current[key], **{str(k): v for k, v in value.items()}}
            else:
                current[key] = value
        new_limits = SafetyLimits.bounded(**current)
        ctrl().set_limits(new_limits)
        save_limits(root, new_limits)
        return get_limits()

    # ---- heater -----------------------------------------------------------------------------
    @app.post("/api/heater/on")
    def heater_on() -> dict[str, Any]:
        guarded(ctrl().heater_on)
        ev("heater_on")
        return status_payload()

    @app.post("/api/heater/off")
    def heater_off() -> dict[str, Any]:
        ctrl().heater_off()
        ev("heater_off")
        return status_payload()

    # ---- print settings + print control ----------------------------------------------
    @app.get("/api/print-settings")
    def get_printer() -> dict[str, Any]:
        return print_settings_payload()

    @app.put("/api/print-settings")
    @_settings_locked
    def put_print_settings(body: dict[str, Any]) -> dict[str, Any]:
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a print is running; abort it before editing")
        current = app.state.print_settings.to_dict()
        for key, value in body.items():
            if isinstance(value, dict) and isinstance(current.get(key), dict):
                current[key] = {**current[key], **value}
            else:
                current[key] = value
        plan = PrintSettings.bounded(current, ctrl().limits)
        app.state.print_settings = plan
        save_print_settings(root, plan)
        return print_settings_payload()

    def _check_feed_budget(plan: PrintSettings, accept_risk: bool) -> float | None:
        """Refuse a print the feed can't supply, unless the operator accepts the risk.

        Returns the verified feed position to compile from (so the exhaustion guard counts down
        from the REAL powder column), or None when it can't be verified and the operator accepted.
        """
        feed_mm, why = live_feed_available_mm(ctrl().snapshot(), roles(plan)[1])
        if accept_risk:
            return feed_mm
        if feed_mm is None:
            raise HTTPException(
                409,
                f"Can't check the powder in the feed: {why}. Home the feed before priming, "
                "or start anyway if you know the feed is full enough.",
            )
        b = feed_budget(plan, feed_mm)
        if b.sufficient is False:
            raise HTTPException(
                409,
                f"Not enough powder in the feed: this print needs {b.demand_mm:.1f} mm of feed "
                f"but the column holds {feed_mm:.1f} mm — it would stop safely after layer "
                f"{b.layers_supported} of {b.layers_total}. Re-prime deeper, or start anyway "
                "for a partial print.",
            )
        return feed_mm

    @app.get("/api/print/feed-budget")
    def print_feed_budget() -> dict[str, Any]:
        feed_mm, why = live_feed_available_mm(ctrl().snapshot(),
                                              roles(app.state.print_settings)[1])
        return {**feed_budget(app.state.print_settings, feed_mm).to_dict(), "unknown_reason": why}

    @app.post("/api/print/start")
    @_settings_locked
    def print_start(body: PrintStartBody) -> dict[str, Any]:
        if unblocking():
            raise HTTPException(409, "the unblocker is running — stop it before printing")
        # The selected job decides the layer COUNT: another computer selecting a different job
        # syncs ITS count into these settings, so put ours back first. Only the count: the layer
        # drop is the operator's pick (selecting a job merely suggests the slicer's), and START
        # must never overwrite it (Matt 2026-12-21: picked 0.2 mm, it printed at the slicer's 0.1).
        sel_job: JobInfo | None = app.state.job
        if sel_job is not None:
            cur = app.state.print_settings.to_dict()
            cur["printing"] = {**cur["printing"], "n_layers": sel_job.layer_count}
            matched = PrintSettings.bounded(cur, ctrl().limits)
            if matched != app.state.print_settings:
                app.state.print_settings = matched
                save_print_settings(root, matched)
                ev("print_settings_matched_job", {"job": sel_job.name,
                                                  "layers": sel_job.layer_count})
        return _start_print(app.state.print_settings, body)

    def _start_print(plan: PrintSettings, body: PrintStartBody, *,
                     placed: dict[str, Any] | None = None,
                     skip_placement: bool = False) -> dict[str, Any]:
        """Start ``plan`` (normally the saved settings; the placement ruler passes a one-run
        paper copy and its own Image X with ``skip_placement``)."""
        cal = backlash_routine()
        if cal is not None and cal.snapshot()["state"] == "running":
            raise HTTPException(409, "a backlash calibration is running; cancel it before printing")
        # Paper mode moves only the printhead over paper: no powder, so no primed bed and no feed.
        if not plan.paper_mode and getattr(app.state, "primed", None) is None:
            raise HTTPException(
                409,
                "prime the bed first — no primed bed state; run priming and capture positions",
            )
        # Report the basic problems (already printing / not armed / bad settings) before the
        # powder budget, and all of them before an auto-log run is opened.
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a print is already running")
        if not ctrl().armed:
            raise HTTPException(409, "not armed — press ARM to take control of the printer")
        reasons = plan.validate(ctrl().limits)
        if reasons:
            raise HTTPException(409, "print settings invalid: " + "; ".join(reasons))
        sel: JobInfo | None = app.state.job
        if plan.meteor_control and sel is not None and sel.pages_per_layer != plan.n_jet_passes:
            m = sel.pages_per_layer
            raise HTTPException(
                409, f"{sel.name} has {m} page{'s' if m > 1 else ''} per layer, one per jet pass, "
                     f"but the print makes {plan.n_jet_passes} — set jet passes to {m}")
        prime = primed_status(app.state.primed, plan)
        if not plan.paper_mode and prime["state"] != "ready" and not body.accept_prime_risk:
            raise HTTPException(
                409,
                f"The primed bed isn't ready for this print: {prime['reason']}. Re-prime the bed, "
                "or start anyway if you know it's right.",
            )
        feed_mm = None if plan.paper_mode else _check_feed_budget(plan, body.accept_feed_risk)
        # Automatic placement: put this job's image where its part sits in the cylinder (sets and
        # reads back Meteor's Image X). Refuses the start if it can't, before any run is opened.
        # Placement is automatic for every print (Image X set per job); the ruler prints at
        # Meteor's own Image X (skip_placement), so it doesn't apply there.
        auto = not skip_placement
        flip_geo = pl_store.load_geometry(root / ".calibrations", "flipped")
        blockers = flipped_start_blockers(
            plan, placement_auto=auto, flipped_placement=(
                flip_geo["pd_to_edge_mm"] is not None or flip_geo["edge_gantry_mm"] is not None))
        if blockers:
            raise HTTPException(409, "; ".join(blockers))
        if not skip_placement:
            placed = apply_placement_for_print()
        heads = _meteor_head_config()
        for w in (heads or {}).get("drive_warnings") or []:
            log.warning("print starting with an over-limit head voltage: %s", w)
        # Open the auto-log run BEFORE starting so the print's own start event lands in it.
        opened = False
        if app.state.auto_log and rec().active is None:
            name = body.name or "print"
            job: JobInfo | None = app.state.job
            rec().start(
                name,
                notes=body.notes,
                metadata={
                    "backend": app.state.backend,
                    "device": ctrl().snapshot()["device"],
                    "limits": ctrl().limits.to_dict(),
                    "print_settings": plan.to_dict(),
                    **({"placement": placed} if placed else {}),
                    # Waveform, palette and drive voltage the heads print with (Meteor's cfg).
                    **({"meteor_heads": heads} if heads else {}),
                    # Link the run to the selected job so Runs is a print-history page (its card can
                    # show the job preview). Absent for a manual print with no job selected.
                    **(
                        {"job_folder": job.dir.name, "job_name": job.name}
                        if job is not None
                        else {}
                    ),
                },
            )
            app.state.auto_run_open = True
            opened = True
        try:
            guarded(printer().start, plan, body.single_step, feed_mm)
        except HTTPException:
            if opened:
                app.state.auto_run_open = False
                rec().stop()
            raise
        # The print is now spreading on this primed bed: it can't be started from again as-is.
        # A paper print spreads no powder, so it leaves the primed bed (if any) untouched.
        if not plan.paper_mode and app.state.primed is not None:
            used = dataclasses.replace(app.state.primed, consumed_at=time.time())
            save_primed(root, used)
            app.state.primed = used
        return printer().snapshot()

    @app.post("/api/print/pause")
    def print_pause() -> dict[str, Any]:
        printer().pause()
        return printer().snapshot()

    @app.post("/api/print/maintenance")
    def print_maintenance() -> dict[str, Any]:
        """Park the printhead for nozzle maintenance (after a pass in flight has printed)."""
        saved = getattr(app.state, "print_settings", None)
        try:
            printer().request_maintenance(
                float(getattr(saved, "maintenance_position_mm", 250.0)))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        ev("maintenance_requested", {})
        return printer().snapshot()

    @app.post("/api/print/maintenance/end")
    def print_maintenance_end() -> dict[str, Any]:
        """DONE for maintenance with no print running: the printhead back to where it was."""
        try:
            printer().end_maintenance()
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return printer().snapshot()

    @app.post("/api/print/resume")
    def print_resume() -> dict[str, Any]:
        guarded(printer().resume)
        return printer().snapshot()

    @app.post("/api/print/step")
    def print_step() -> dict[str, Any]:
        guarded(printer().step)
        return printer().snapshot()

    @app.post("/api/print/abort")
    def print_abort() -> dict[str, Any]:
        printer().abort()
        return printer().snapshot()

    @app.post("/api/print/single-step")
    def print_single_step(body: SingleStepBody) -> dict[str, Any]:
        guarded(printer().set_single_step, body.on)
        return printer().snapshot()

    @app.get("/api/print/steps")
    def print_steps() -> dict[str, Any]:
        return {
            "steps": [
                {
                    "index": s.index,
                    "phase": s.phase,
                    "layer": s.layer,
                    "kind": s.kind,
                    "axis": s.axis,
                    "value": s.value,
                    "label": s.label,
                }
                for s in printer().steps
            ]
        }

    @app.post("/api/print/seek")
    def print_seek(body: SeekBody) -> dict[str, Any]:
        guarded(printer().seek, body.index)
        return printer().snapshot()

    # ---- sliced jobs (Meteor RIP folders) --------------------------------------------------
    @app.get("/api/jobs")
    def list_jobs() -> dict[str, Any]:
        return {"jobs": [j.to_dict() for j in jobs.scan()], "roots": [str(r) for r in jobs.roots]}

    @app.get("/api/meteor/status")
    def meteor_status() -> dict[str, Any]:
        """Pre-flight: does Meteor have a complete job loaded to fire for the selected build?

        Read-only (no motion, no firing). Firing itself is done by MetPrint from the hot folder;
        this only reports whether the selected job's RIP output is present + complete there, so the
        operator never sweeps the printhead over a bed that will receive no binder."""
        svc: MeteorService | None = app.state.meteor
        # Head voltages saved in Meteor's cfg that take an ASIC past its drive limit.
        heads = _meteor_head_config()
        drive = {"drive_warnings": (heads or {}).get("drive_warnings") or []}
        if svc is not None:
            return {**svc.status(app.state.job).to_dict(), "remote_api": True, **drive}
        adapter = HotFolderMeteorAdapter(list(jobs.roots))
        return {**adapter.status(app.state.job).to_dict(), "remote_api": False, **drive}

    def _local_meteor_cfg() -> MeteorCfg | None:
        """Meteor's cfg when it is readable here (Meteor runs on this PC, or --meteor-cfg)."""
        s: MeteorService | None = app.state.meteor
        if meteor_cfg is None and (s is None or not s.is_local):
            return None
        p = resolve_cfg_path(meteor_cfg)
        return MeteorCfg.load(p) if p else None

    def waveform_report() -> dict[str, Any] | None:
        c = _local_meteor_cfg()
        return slot_report(c, WaveformSpecs.load(root / ".waveform_specs.json")) if c else None

    def _drive_cap(pcc: int, hdc: int, offsets: list[float]) -> float | None:
        c = _local_meteor_cfg()
        if c is None:
            return None
        cap = c.drive_check(pcc, hdc, None, offsets=offsets or None)["max_head_voltage"]
        return float(cap) if cap is not None else None

    def _install_waveform_library() -> dict[str, Any] | None:
        """Shared settings › waveforms -> free Meteor cfg slots (once each); None = nothing here."""
        c = _local_meteor_cfg()
        if c is None or shared_dir is None:
            return None
        res = install_library(c, shared_dir / "waveforms")
        if res["installed"]:
            mark_slots_edited(root, time.time())
        app.state.waveform_library = {"installed": len(res["installed"]), "names": res["installed"],
                                      "no_slot": res["no_slot"],
                                      "restart_required": res["restart_required"]}
        return res

    def _meteor_restart_if_needed() -> Callable[[], None] | None:
        """MetPrint loads cfg slots only at start-up: restart it first if VPI added slots since."""
        s: MeteorService | None = app.state.meteor
        if s is None or not s.is_local:
            return None
        running = s.running_app()
        if restart_needed(slots_edited_at(root), (running or {}).get("started")):
            return s.restart_and_wait
        return None

    def unblocking() -> bool:
        u: Unblocker | None = getattr(app.state, "unblocker", None)
        return bool(u and u.running)

    def meteor_svc() -> MeteorService:
        svc: MeteorService | None = app.state.meteor
        if svc is None:
            raise HTTPException(
                409,
                "Meteor Remote API not configured — start vpi-serve with --meteor-host "
                "(localhost on the controller PC)",
            )
        return svc

    @app.get("/api/meteor/telemetry")
    def meteor_telemetry() -> dict[str, Any]:
        """Head temperature, encoder, queued/last spits, per-layer confirms. Read-only."""
        svc: MeteorService | None = app.state.meteor
        if svc is None:
            return {"enabled": False}
        return svc.telemetry()

    def _wait_printhead_still(timeout_s: float = 60.0) -> None:
        deadline = time.monotonic() + timeout_s
        time.sleep(0.3)  # let the controller register the move before trusting "complete"
        while time.monotonic() < deadline:
            tel = ctrl().snapshot().get("telemetry") or {}
            if (tel.get("motion_complete") or {}).get(str(_PRINTHEAD_AXIS)) is True:
                return
            time.sleep(0.1)
        raise HTTPException(409, "printhead did not reach the spittoon in time; nothing fired")

    @app.post("/api/meteor/spit")
    def meteor_spit(body: MeteorSpitBody) -> dict[str, Any]:
        """Manual nozzle-clearing spit. Always position-interlocked (printhead stopped over the
        spittoon = the plan's purge position), so it can never put binder on the bed.

        - no print running: spit now; ``park`` first drives the printhead to the spittoon.
        - print RUNNING (needs ``confirm_during_print``): only for Meteor-controlled prints; the
          spit is queued and fires the next time the head stops over the spittoon.
        - print PAUSED (needs ``confirm_during_print``): spit now if the head is over the spittoon.
        """
        svc = meteor_svc()
        state = printer().state
        busy = state in (PrintState.RUNNING, PrintState.PAUSED)
        if busy and not body.confirm_during_print:
            raise HTTPException(409, "a print is in progress — confirm to spit during the print")
        if body.anywhere and state == PrintState.RUNNING:
            raise HTTPException(409, "won't jet off the spittoon while printing — pause first")
        if state == PrintState.RUNNING:
            plan = printer().plan
            if body.cancel:
                svc.cancel_queued_spit()
                ev("meteor_spit_cancelled")
                return {"queued": False, "cancelled": True, "telemetry": svc.telemetry()}
            if plan is None or not plan.meteor_control:
                raise HTTPException(
                    409,
                    "this print isn't under Meteor control, so there's no safe spit window — "
                    "pause with the printhead over the spittoon, then spit",
                )
            svc.queue_spit(body.count)
            ev("meteor_spit_queued", {"count": body.count})
            return {"queued": True, "fired": False, "count": body.count,
                    "detail": "will spit the next time the printhead stops over the spittoon"}
        if body.operator_confirms_position and busy:
            raise HTTPException(409, "the by-eye position override isn't allowed during a print")
        if body.freq_hz:  # a spit at the base frequency: that one is flagged where it's set
            overclock_guard(body.freq_hz, slot_limit_hz(waveform_report(), 0),
                            body.confirm_overclock)
        if body.park:
            axes_unlocked()
            _park_printhead(svc, busy)
        try:
            rec_ = svc.spit(body.count, "manual" + (" (paused print)" if busy else ""),
                            pcc=body.pcc, hdc=body.hdc, freq_hz=body.freq_hz,
                            attested=body.operator_confirms_position, anywhere=body.anywhere)
        except SpitInterlockError as exc:
            raise HTTPException(409, f"not spitting: {exc}") from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except (MeteorError, OSError, TimeoutError) as exc:
            raise HTTPException(502, f"Meteor rejected the spit: {exc}") from exc
        ev("meteor_spit", {"count": rec_.count, "position_mm": rec_.position_mm,
                           "reason": rec_.reason})
        return {"queued": False, "fired": True, "count": rec_.count,
                "position_mm": rec_.position_mm, "reason": rec_.reason}

    def _park_for_unblock() -> None:
        axes_unlocked()
        _park_printhead(meteor_svc(), False)

    def _park_printhead(svc: MeteorService, busy: bool) -> None:
        if busy:
            raise HTTPException(409, "won't move the printhead during a paused print — "
                                     "jog it to the spittoon yourself, then spit")
        guarded(ctrl().move_absolute, _PRINTHEAD_AXIS, svc.spittoon_mm())
        _wait_printhead_still()

    @app.post("/api/meteor/clean")
    def meteor_clean(body: MeteorCleanBody) -> dict[str, Any]:
        """Timed clean: spit continuously for ``duration_s`` at ``freq_hz`` over the spittoon
        (interlocked per ~1 s chunk). Not while a print runs; while paused only with
        ``confirm_during_print``. Progress is in /api/meteor/telemetry ``clean``."""
        svc = meteor_svc()
        state = printer().state
        if state == PrintState.RUNNING:
            raise HTTPException(409, "can't clean while a print is running — pause it over the "
                                     "spittoon first")
        busy = state == PrintState.PAUSED
        if busy and not body.confirm_during_print:
            raise HTTPException(409, "a print is paused — confirm to clean during it")
        if body.operator_confirms_position and busy:
            raise HTTPException(409, "the by-eye position override isn't allowed during a print")
        overclock_guard(body.freq_hz, slot_limit_hz(waveform_report(), 0), body.confirm_overclock)
        if body.park:
            axes_unlocked()
            _park_printhead(svc, busy)
        try:
            job_ = svc.start_clean(body.duration_s, body.freq_hz, body.pcc, body.hdc,
                                   attested=body.operator_confirms_position,
                                   anywhere=body.anywhere)
        except SpitInterlockError as exc:
            raise HTTPException(409, f"not cleaning: {exc}") from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except (MeteorError, OSError, TimeoutError) as exc:
            raise HTTPException(502, f"Meteor: {exc}") from exc
        ev("meteor_clean", {k: job_[k] for k in ("duration_s", "freq_hz", "target", "total")})
        return job_

    @app.post("/api/meteor/clean/cancel")
    def meteor_clean_cancel() -> dict[str, Any]:
        svc = meteor_svc()
        svc.cancel_clean()
        ev("meteor_clean_cancel")
        return {"cancelling": True, "clean": svc.clean_status()}

    # Remote access: tunnel on/off, passcode, and the login for tunnel visitors.
    app.state.remote = remote
    app.include_router(build_remote_router(remote, ev))

    # Meteor control page: manual controls, live calibration, cfg/waveforms, restart.
    app.include_router(
        build_meteor_router(
            svc_fn=lambda: app.state.meteor,
            print_busy_fn=lambda: printer().state in (PrintState.RUNNING, PrintState.PAUSED),
            event_fn=ev,
            cfg_path=meteor_cfg,
            health_fn=lambda: getattr(app.state, "meteor_health", None),
            outputs_fn=lambda: getattr(app.state, "meteor_outputs", None),
            safety_fn=lambda: getattr(app.state, "meteor_safety", None),
            limit_fn=lambda: slot_limit_hz(waveform_report(), 0),
        )
    )
    app.include_router(build_unblocker_router(
        report_fn=waveform_report, specs_path=root / ".waveform_specs.json",
        unblocker_fn=lambda: app.state.unblocker,
        print_busy_fn=lambda: printer().state in (PrintState.RUNNING, PrintState.PAUSED),
        event_fn=ev,
        cfg_fn=_local_meteor_cfg,
        park_fn=_park_for_unblock,
        library_fn=_install_waveform_library,
        library_status_fn=lambda: getattr(app.state, "waveform_library", None),
        slots_edited_fn=lambda: mark_slots_edited(root, time.time()),
        restart_fn=_meteor_restart_if_needed,
        library_dir_fn=lambda: shared_dir / "waveforms" if shared_dir else None,
    ))

    # IDS bridge: the ink delivery system GUI (github.io) posts its status here; the console
    # reads it and queues commands the IDS GUI picks up (api/ids_bridge_routes.py).
    app.state.ids_bridge = IdsBridge()
    app.include_router(build_ids_bridge_router(app.state.ids_bridge))

    # Image placement: where the selected job prints in the build cylinder (Meteor's Image X).
    def _encoder_scale_ppm() -> float:
        c = encoder_cal.load(root / ".calibrations")
        return float(c["scale_ppm"]) if c and isinstance(c.get("scale_ppm"), (int, float)) else 0.0

    placement_router, apply_placement_for_print = build_placement_router(
        folder_fn=lambda: root / ".calibrations",
        job_fn=lambda: app.state.job,
        meteor_fn=lambda: app.state.meteor,
        scale_ppm_fn=_encoder_scale_ppm,
        snapshot_fn=lambda: ctrl().snapshot(),
        printing_fn=lambda: printer().state in (PrintState.RUNNING, PrintState.PAUSED),
        plan_fn=lambda: app.state.print_settings,
        run_report_fn=lambda run: _encoder_report(run),
        event_fn=ev,
        layout_fn=lambda: str(getattr(app.state.print_settings, "bed_layout", "standard")),
        jobs_root_fn=lambda: next((r for r in jobs.roots if r.is_dir()), None),
        select_job_fn=lambda job: setattr(app.state, "job", job),
        # under the settings lock like /api/print/start: no ruler print starts mid-sync
        start_print_fn=_settings_locked(lambda plan, extra: _start_print(
            plan, PrintStartBody(name="placement ruler"), placed=extra, skip_placement=True)),
    )
    app.include_router(placement_router)

    @app.post("/api/jobs/select")
    @_settings_locked
    def select_job(body: JobSelectBody) -> dict[str, Any]:
        path = Path(body.path)
        if not jobs.within_roots(path) or not (path / "job_info.json").is_file():
            raise HTTPException(
                400, "job must be a job_info.json folder under a configured jobs root"
            )
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a print is running; abort it before changing the job")
        try:
            job = load_job(path)
        except (OSError, ValueError, KeyError) as exc:
            raise HTTPException(400, f"could not read job: {exc}") from exc
        app.state.job = job
        current = app.state.print_settings.to_dict()
        current["printing"] = {**current["printing"], **job.print_settings_patch()["printing"]}
        plan = PrintSettings.bounded(current, ctrl().limits)
        app.state.print_settings = plan
        save_print_settings(root, plan)
        ev(
            "job_selected",
            {"job": job.name, "layers": job.layer_count, "layer_mm": job.layer_height_mm},
        )
        return {"job": job_payload(), "print_settings": print_settings_payload()}

    @app.post("/api/jobs/clear")
    def clear_job() -> dict[str, Any]:
        app.state.job = None
        return {"job": None}

    @app.post("/api/jobs/archive")
    def archive_job_route(body: dict[str, Any]) -> dict[str, Any]:
        """Move a completed job's folder into the hot folder's ``_archive/`` from the Jobs page.
        Refuses the job currently printing. The job stays listed (flagged ``archived``), out of the
        active print path."""
        folder = body.get("folder")
        if not isinstance(folder, str) or not folder:
            raise HTTPException(400, "folder required")
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            cur = app.state.job
            if cur is not None and cur.dir.name == folder:
                raise HTTPException(409, "cannot archive the job that is currently printing")
        try:
            dest = jobs.archive_job(folder)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if app.state.job is not None and app.state.job.dir.name == folder:
            app.state.job = None  # the selected job just moved; clear the stale selection
        return {"folder": folder, "archived_to": str(dest)}

    @app.get("/api/jobs/current/layers/{layer}.png")
    def job_layer_png(layer: int) -> Response:
        job: JobInfo | None = app.state.job
        if job is None:
            raise HTTPException(404, "no job selected")
        try:
            data = layer_png(job, layer)
        except IndexError as exc:
            raise HTTPException(404, str(exc)) from exc
        return Response(
            content=data,
            media_type="image/png",
            headers={"Cache-Control": "no-cache", "ETag": f'"{job.dir.name}-{layer}"'},
        )

    @app.get("/api/jobs/by-folder/{folder}/layers/{layer}.png")
    def job_layer_by_folder(folder: str, layer: int) -> Response:
        """Serve a layer PNG from a SPECIFIC job folder (incl. _archive), regardless of the
        selected job — the Runs/Analysis stills-vs-CAD compare needs any run's job layer.
        `folder` is matched against scanned job folders only (no path traversal /
        arbitrary reads)."""
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None:
            raise HTTPException(404, f"no job folder {folder!r}")
        try:
            data = layer_png(job, layer)
        except IndexError as exc:
            raise HTTPException(404, str(exc)) from exc
        return Response(
            content=data,
            media_type="image/png",
            headers={"Cache-Control": "no-cache", "ETag": f'"{folder}-{layer}"'},
        )

    # ---- nozzle check: a printable ladder where every nozzle draws its own dash ---------------
    @app.post("/api/nozzle-check/job")
    def nozzle_check_job(body: LadderBody) -> dict[str, Any]:
        """Write a one-layer nozzle-check ladder job into the hot folder (the first jobs root), to
        print like any job; its bed photo is then analysed for missing dashes."""
        roots = [r for r in jobs.roots if r.is_dir()]
        if not roots:
            raise HTTPException(409, "no sliced-jobs folder to write the test job into")
        try:
            d = write_ladder_job(roots[0], first=body.first, last=body.last, groups=body.groups,
                                 dash_mm=body.dash_mm)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        ev("nozzle_check_job", {"folder": d.name, "first": body.first, "last": body.last})
        return {"folder": d.name, "path": str(d)}

    @app.get("/api/nozzle-check/layout/{folder}")
    def nozzle_check_layout(folder: str) -> dict[str, Any]:
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None or not (job.dir / "nozzle_ladder.json").is_file():
            raise HTTPException(404, f"{folder!r} is not a nozzle-check job")
        return json.loads((job.dir / "nozzle_ladder.json").read_text())  # type: ignore[no-any-return]
    # ---- nozzle coverage: which head nozzles a job uses ---------------------------------------
    _nozzle_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
    _meteor_cal: dict[str, Any] = {"t": 0.0, "cal": None}

    def _meteor_calibration() -> dict[str, Any] | None:
        """Meteor's calibration (missing nozzles, image position), cached 60 s. Each read makes
        MetIndustrial log routine errors, so don't poll it."""
        svc = app.state.meteor
        if svc is None:
            return None
        if time.monotonic() - _meteor_cal["t"] > 60.0:
            try:
                svc.ensure_connected()
                _meteor_cal["cal"] = svc.client.get_calibration()
            except Exception as exc:  # noqa: BLE001 - coverage still works without Meteor
                log.info("nozzle coverage: no Meteor calibration (%s)", exc)
                _meteor_cal["cal"] = None
            _meteor_cal["t"] = time.monotonic()
        cal = _meteor_cal["cal"]
        return cal if isinstance(cal, dict) else None

    def _nozzle_usage(folder: str, missing: str | None, keep_arrays: bool = False
                      ) -> dict[str, Any]:
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None:
            raise HTTPException(404, f"no job folder {folder!r}")
        cal = _meteor_calibration()
        if missing is not None:
            miss, source = parse_missing(missing), "query"
        elif cal is not None:
            miss, source = parse_missing(cal.get("MissingNozzles")), "meteor"
        else:
            miss, source = [], "none"
        offset = image_offset_px(cal.get("ImagePositions"), job.dpi) if cal else 0
        mtime = max((pg.stat().st_mtime for pg in job.pages), default=0.0)
        key = (folder, mtime, tuple(miss), offset, keep_arrays)
        if key not in _nozzle_cache:
            res = job_usage(job, y_offset_px=offset, missing=miss, keep_arrays=keep_arrays)
            res["missing_source"] = source
            res["offset_source"] = "meteor" if cal else "assumed 0"
            _nozzle_cache[key] = res
            while len(_nozzle_cache) > 16:
                _nozzle_cache.pop(next(iter(_nozzle_cache)))
        return _nozzle_cache[key]

    @app.get("/api/jobs/by-folder/{folder}/nozzle-usage")
    def job_nozzle_usage(folder: str, missing: str | None = None) -> dict[str, Any]:
        """Which head nozzles each layer uses, and where missing nozzles (Meteor's list, or a
        what-if list "head:nozzle,...") hit the part."""
        return {k: v for k, v in _nozzle_usage(folder, missing).items() if not k.startswith("_")}

    @app.get("/api/jobs/by-folder/{folder}/nozzle-usage.png")
    def job_nozzle_usage_png(folder: str, missing: str | None = None) -> Response:
        return Response(usage_map_png(_nozzle_usage(folder, missing, keep_arrays=True)),
                        media_type="image/png")

    @app.get("/api/jobs/by-folder/{folder}/preview.png")
    def job_preview_by_folder(folder: str) -> Response:
        """Serve the slicer's splash/preview image for a job folder as a PNG. 404 when the job has
        no preview or the file can't be decoded."""
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None:
            raise HTTPException(404, f"no job folder {folder!r}")
        try:
            data = preview_png(job)
        except (IndexError, OSError) as exc:
            raise HTTPException(404, str(exc)) from exc
        return Response(
            content=data,
            media_type="image/png",
            headers={"Cache-Control": "no-cache", "ETag": f'"{folder}-preview"'},
        )

    @app.post("/api/macro/{name}")
    def run_macro(name: str) -> dict[str, Any]:
        if name not in MACROS:
            raise HTTPException(400, f"unknown macro {name!r}; known: {sorted(MACROS)}")
        guarded(printer().start_macro, name, macro_steps(name, ctrl().limits))
        return printer().snapshot()

    @app.get("/api/macros")
    def list_macros() -> dict[str, Any]:
        return {"macros": MACROS}

    # ---- priming (powder-prep) routine -----------------------------------------------------
    @app.get("/api/priming")
    def get_priming() -> dict[str, Any]:
        return priming_payload()

    @app.put("/api/priming")
    @_settings_locked
    def put_priming(body: dict[str, Any]) -> dict[str, Any]:
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a routine is running; abort it before editing")
        current = app.state.priming.to_dict()
        current.update(body)
        settings = PrimingSettings.bounded(current, ctrl().limits)
        app.state.priming = settings
        save_priming(root, settings)
        return priming_payload()

    @app.post("/api/priming/run")
    @_settings_locked
    def run_priming() -> dict[str, Any]:
        settings: PrimingSettings = app.state.priming
        reasons = settings.validate(ctrl().limits)
        plan_now: PrintSettings = app.state.print_settings
        if plan_now.bed_layout == "flipped":
            # Flipped priming spreads between the measured flipped positions; without them it
            # would sweep the standard way and push the powder off the bed.
            missing = [f for f in ("flip_spread_start_mm", "flip_spread_end_mm")
                       if getattr(plan_now, f) is None]
            if missing:
                reasons.append("flipped bed: measure these positions first: " + ", ".join(missing))
        if reasons:
            raise HTTPException(409, "priming settings invalid: " + "; ".join(reasons))
        guarded(printer().start_macro, "priming",
                compile_priming_setup(settings, ctrl().limits, app.state.print_settings))
        return printer().snapshot()

    # ---- primed bed state (piston snapshot a print starts from) ----------------------------
    @app.get("/api/primed")
    def get_primed() -> dict[str, Any]:
        primed: PrimedState | None = app.state.primed
        return {
            "primed": primed.to_dict() if primed is not None else None,
            "status": primed_status(primed, app.state.print_settings),
        }

    @app.post("/api/primed/capture")
    def capture_primed() -> dict[str, Any]:
        tel = ctrl().snapshot()["telemetry"]
        positions = tel["positions"] if tel else None
        if not positions or "1" not in positions or "2" not in positions:
            raise HTTPException(
                409, "connect and read positions before capturing the primed bed state"
            )
        plan: PrintSettings = app.state.print_settings
        part_mm, feed_mm = primed_positions(positions, plan)
        state = PrimedState(
            part_mm=part_mm, feed_mm=feed_mm, captured_at=time.time(),
            plan_fingerprint=plan_fingerprint(plan),
        )
        save_primed(root, state)
        app.state.primed = state
        ev("primed_captured", state.to_dict())
        return {"primed": state.to_dict(), "status": primed_status(state, plan)}

    @app.get("/api/events")
    def get_events() -> dict[str, Any]:
        return {"events": app.state.events.recent(200)}

    @app.get("/api/auto-log")
    def get_auto_log() -> dict[str, Any]:
        return {"enabled": app.state.auto_log}

    @app.put("/api/auto-log")
    def put_auto_log(body: AutoLogBody) -> dict[str, Any]:
        app.state.auto_log = body.enabled
        return {"enabled": app.state.auto_log}

    # ---- recording --------------------------------------------------------------------------
    @app.post("/api/recording/start")
    def recording_start(body: RecordingStartBody) -> dict[str, Any]:
        if rec().active is not None:
            raise HTTPException(409, "already recording")
        run = rec().start(
            body.name,
            notes=body.notes,
            metadata={
                "backend": app.state.backend,
                "device": ctrl().snapshot()["device"],
                "limits": ctrl().limits.to_dict(),
            },
        )
        return {"run": run.name}

    @app.post("/api/recording/stop")
    def recording_stop() -> dict[str, Any]:
        run = rec().stop()
        return {"run": run.name if run else None, "stopped": run is not None}

    @app.get("/api/recording/status")
    def recording_status() -> dict[str, Any]:
        recording: dict[str, Any] = status_payload()["recording"]
        return recording

    def _scan_drives() -> list[Any]:
        """Mounted offload drives to include when enumerating/resolving runs. Disabled by
        ``VPI_DISABLE_DRIVE_SCAN`` so tests stay hermetic (never see the dev's real drives); a test
        can still inject explicit fake drive roots via ``VPI_FAKE_DRIVES`` (os.pathsep-joined)."""
        if os.environ.get("VPI_DISABLE_DRIVE_SCAN"):
            fake = os.environ.get("VPI_FAKE_DRIVES", "")
            return [
                Drive(name=Path(p).name, path=p, total_bytes=0, free_bytes=0)
                for p in fake.split(os.pathsep)
                if p
            ]
        return list_drives()

    def _run_dir_opt(run: str) -> Path | None:
        """Resolve a run's directory across the local root AND every mounted drive's vpi-runs/
        folder (local-first), or None when no location has it. Raises HTTP 400 on a bad/traversing
        name. Lets an offloaded run stay reachable by every run route."""
        try:
            found = resolve_run_across(run_roots(root, _scan_drives()), run)
        except ValueError as exc:
            raise HTTPException(400, "bad run") from exc
        return found[0] if found is not None else None

    def _run_dir(run: str) -> Path:
        """Resolve across roots; 400 "bad run" when the run exists nowhere. Preserves the contract
        of the run-file / archive / timelapse / delete routes (a bad/missing run is a 400)."""
        d = _run_dir_opt(run)
        if d is None:
            raise HTTPException(400, "bad run")
        return d

    def _run_dir_404(run: str) -> Path:
        """Resolve across roots; 404 "unknown run" when the run exists nowhere. Preserves the
        contract of the plots / meta / analysis / vision-file routes (missing run is a 404)."""
        d = _run_dir_opt(run)
        if d is None:
            raise HTTPException(404, "unknown run")
        return d

    @app.get("/api/recordings")
    def recordings() -> dict[str, Any]:
        # Union runs across the local experiments root AND every mounted drive's vpi-runs/ folder,
        # so an offloaded run stays visible in the browser (FLIR-parity). Deduped by name; each row
        # carries `locations` (e.g. ["local"], ["FLIR SSD"], or both).
        active = rec().active
        labeled = [
            (lib, list_runs_in(r, active=active)) for lib, r in run_roots(root, _scan_drives())
        ]
        return {"runs": merge_runs(labeled)}

    @app.get("/api/recordings/{run}/archive.zip")
    def recording_archive(run: str) -> Response:
        """Stream a zip of the whole run directory (telemetry, motion_profiles, events, manifest,
        layers, metadata, and any nested vision/ stills+sidecars). Same run-name validation as the
        run-file route: the resolved directory must sit directly under ``root`` (no traversal)."""
        run_dir = _run_dir(run)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(run_dir.rglob("*")):
                if path.is_file():
                    zf.write(path, arcname=str(path.relative_to(run_dir.parent).as_posix()))
        buffer.seek(0)
        return Response(
            content=buffer.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{run}.zip"'},
        )

    @app.get("/api/recordings/{run}/timelapse.gif")
    def recording_timelapse(
        run: str, source: str = "science", stage: str | None = None, fps: float = 6.0
    ) -> Response:
        """Animated-GIF timelapse of a run (#4). ``source=science`` (default) uses the per-layer
        science stills for one ``stage`` (defaults to the fullest); ``source=overview`` uses the
        time-ordered wide-view overview frames. 404 when the run has no frames for that source. GIF
        so it plays inline in an <img> with no codec dependency."""
        run_dir = _run_dir(run)
        from vention_printer_interface.vision.timelapse import (
            best_stage,
            build_overview_timelapse_gif,
            build_timelapse_gif,
        )
        fps = min(max(fps, 0.5), 30.0)
        if source == "overview":
            data = build_overview_timelapse_gif(run_dir, fps)
            label = "overview"
            empty = "no overview frames recorded for this run"
        elif source == "science":
            chosen = stage or best_stage(run_dir)
            if chosen is None:
                raise HTTPException(404, "no science-cam stills recorded for this run")
            data = build_timelapse_gif(run_dir, chosen, fps)
            label = chosen
            empty = f"no {chosen} stills for this run"
        else:
            raise HTTPException(400, f"bad source {source!r} (science | overview)")
        if data is None:
            raise HTTPException(404, empty)
        return Response(
            content=data,
            media_type="image/gif",
            headers={"Content-Disposition": f'inline; filename="{run}_{label}_timelapse.gif"'},
        )

    @app.delete("/api/recordings/{run}")
    def recording_delete(run: str) -> dict[str, Any]:
        """Delete a run directory (telemetry, stills, everything). Refuses the run currently being
        recorded (409). Same run-name validation as the archive/file routes (no traversal)."""
        run_dir = _run_dir(run)
        active = rec().current_run_dir
        if active is not None and active.resolve() == run_dir:
            raise HTTPException(409, "cannot delete the run that is currently recording")
        shutil.rmtree(run_dir)
        return {"run": run, "deleted": True}

    @app.post("/api/recordings/{run}/restore")
    def recording_restore(run: str) -> dict[str, Any]:
        """Move an offloaded run from its drive back to the local experiments root (copy -> verify
        -> delete the drive copy), the reverse of a Move offload. 400 bad name, 404 when the run
        isn't on any mounted drive, 409 when it is already present locally (so a restore can't
        overwrite)."""
        try:
            src = restore_source(run_roots(root, _scan_drives()), run)
        except ValueError as exc:
            raise HTTPException(400, "bad run") from exc
        if src is None:
            raise HTTPException(404, "run is not on a mounted drive")
        dest = root / run
        if dest.exists():
            raise HTTPException(409, "run is already present locally")
        res = move_run(src, dest)
        if not res.verified:
            raise HTTPException(500, "; ".join(res.errors) or "restore failed verification")
        ev("recording_restore", {"run": run, "files": res.files_copied})
        return {"run": run, "restored": True, "files": res.files_copied}

    @app.put("/api/recordings/{run}/meta")
    def recording_meta(run: str, body: RecordingMetaBody) -> dict[str, str]:
        """Edit a run's human-readable name/notes in its metadata.json (all other keys preserved).

        Writes the same ``experiment.name`` / ``experiment.notes`` keys the recorder writes at
        start and the recordings list reads back, so an edit round-trips through the list.
        """
        run_dir = _run_dir_404(run)
        meta_path = run_dir / "metadata.json"
        try:
            loaded = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            loaded = {}
        meta: dict[str, Any] = loaded if isinstance(loaded, dict) else {}
        raw_experiment = meta.get("experiment")
        experiment: dict[str, Any] = raw_experiment if isinstance(raw_experiment, dict) else {}
        meta["experiment"] = experiment
        if body.name is not None:
            experiment["name"] = body.name
        if body.notes is not None:
            experiment["notes"] = body.notes
        meta_path.write_text(json.dumps(meta, indent=2, default=str))
        return {"name": experiment.get("name", ""), "notes": experiment.get("notes", "")}

    @app.post("/api/recordings/{run}/reveal")
    def recording_reveal(run: str) -> dict[str, Any]:
        """Reveal a run's metadata on disk in the OS file browser (operator is local — localhost).

        Returns the absolute path either way so the UI can show/copy it even where opening a file
        browser isn't possible (headless/remote). The ``open`` call is best-effort glue: a failure
        (or a non-desktop host) still returns the path with ``revealed: false`` and a reason.
        """
        # Resolve across the local root AND mounted drives, so an offloaded run reveals on its drive
        # (was a 400 "bad run" for any run not under the local experiments root).
        run_dir = _run_dir_opt(run)
        if run_dir is None:
            raise HTTPException(400, "bad run")
        try:
            target = _run_reveal_target(run_dir.parent, run)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        revealed, note = False, ""
        # macOS: `open -R` selects the file in Finder; Linux/Windows: open the containing folder.
        opener = (
            ["open", "-R", str(target)] if sys.platform == "darwin"
            else ["xdg-open", str(target.parent)] if sys.platform.startswith("linux")
            else ["explorer", str(target.parent)] if sys.platform.startswith("win") else None
        )
        if opener is None:
            note = f"no file browser opener for platform {sys.platform!r}"
        else:
            try:
                subprocess.run(opener, check=True, capture_output=True, timeout=5.0)
                revealed = True
            except Exception as exc:  # noqa: BLE001 - reveal is best-effort; report, never 500
                note = f"could not open a file browser: {exc}"
                log.warning("reveal failed for %s: %s", run, exc)
        return {"run": run, "path": str(target), "revealed": revealed, "note": note}

    @app.get("/api/recordings/{run}/{name}")
    def recording_file(run: str, name: str) -> FileResponse:
        if name not in RUN_FILES:
            raise HTTPException(404, "unknown file")
        run_dir = _run_dir(run)  # local or a mounted drive
        target = (run_dir / name).resolve()
        if target.parent != run_dir.resolve() or not target.exists():
            raise HTTPException(400, "bad run")
        return FileResponse(target)

    # ---- data offload (verified copy of runs to a picked external drive) ----------------------
    def _offload_job() -> OffloadJob | None:
        return getattr(app.state, "offload_job", None)

    def _source_run_names() -> list[str]:
        try:
            return sorted((p.name for p in root.iterdir() if p.is_dir()), reverse=True)
        except OSError:
            return []

    @app.get("/api/offload/drives")
    def offload_drives() -> dict[str, Any]:
        return {"drives": [drive_dict(d) for d in list_drives()]}

    @app.get("/api/offload/plan")
    def offload_plan_endpoint(dest: str = Query(...)) -> dict[str, Any]:
        dpath = Path(dest)
        if not dpath.is_dir():
            raise HTTPException(400, "destination is not a mounted directory")
        job = _offload_job()
        return {"plan": offload_plan(_source_run_names(), dpath),
                "job": job.snapshot() if job is not None else {"state": "idle"}}

    @app.get("/api/offload/job")
    def offload_job_status() -> dict[str, Any]:
        job = _offload_job()
        return job.snapshot() if job is not None else {"state": "idle"}

    @app.post("/api/offload/start")
    def offload_start(body: OffloadStartBody) -> dict[str, Any]:
        running = _offload_job()
        if running is not None and running.snapshot()["state"] == "running":
            raise HTTPException(409, "an offload is already running")
        dpath = Path(body.dest)
        if not dpath.is_dir():
            raise HTTPException(400, "destination is not a mounted directory")
        names = _source_run_names()
        if body.runs is not None:
            known = set(names)
            chosen = [r for r in body.runs if r in known]
        elif body.move:  # move all local runs (a move deletes source, so 'present' can't skip)
            chosen = names
        else:  # copy: every run not already on the drive
            present = {p["run"] for p in offload_plan(names, dpath) if p["at_dest"]}
            chosen = [r for r in names if r not in present]
        if not chosen:
            raise HTTPException(400, "no runs to copy (all already present, or none matched)")
        job = OffloadJob(root, dpath, chosen, mode="move" if body.move else "copy")
        app.state.offload_job = job
        job.start_thread()
        ev("offload_start", {"dest": str(dpath), "runs": len(chosen),
                             "mode": "move" if body.move else "copy"})
        return job.snapshot()

    @app.post("/api/offload/cancel")
    def offload_cancel() -> dict[str, Any]:
        job = _offload_job()
        if job is None:
            raise HTTPException(409, "no offload to cancel")
        job.cancel()
        return job.snapshot()

    # ---- vision (overview + science cameras) -------------------------------------------------
    @app.get("/api/vision/status")
    def vision_status() -> dict[str, Any]:
        vision = vision_service()
        active_roles: list[str] = []
        if overview_src() is not None:
            active_roles.append(camera_config.overview.role)
        if vision is not None:
            active_roles.append(camera_config.science.role)
        # The camera service is often idle between prints; print stills then load the SAVED
        # calibration (science upload route), so report that one rather than "none".
        calib: Calibration | None = (vision.calibration if vision is not None
                                     else load_calibration(vision_calibration_path))
        unresolved: list[str] = list(getattr(app.state, "vision_unresolved_roles", []))
        return {
            "cameras": active_roles,
            "calibration": calib.version if calib is not None else None,
            # the photo size the loaded calibration was fitted on (it is applied only at this size)
            "calibration_image_size": (
                list(calib.image_size) if calib is not None and calib.image_size else None
            ),
            "queue": {"drops": vision.drops if vision is not None else 0},
            "active": bool(active_roles),
            "roles_resolved": not unresolved,
            "unresolved": unresolved,
        }

    # ---- camera-center sweep (browser-driven: the client steps the recoater + captures per pose,
    #      the server scores each frame's bore offset and picks the centering pose) ----------------
    def _center_sweep() -> dict[str, Any] | None:
        return getattr(app.state, "center_sweep", None)

    def _sweep_poses(start: float, span: float, step: float, end_mm: float) -> list[float]:
        n = int(round(span / step))
        poses = [round(start + i * step, 3) for i in range(-n, n + 1)]
        return [p for p in poses if 0.0 <= p <= end_mm]

    @app.post("/api/vision/center-sweep/session")
    def center_sweep_start(body: CenterSweepStartBody) -> dict[str, Any]:
        plan: PrintSettings = app.state.print_settings
        start = body.start_mm
        if start is None:
            start = plan.capture_recoater_mm if plan.capture_recoater_mm > 0 else 0.0
        poses = _sweep_poses(start, body.span_mm, body.step_mm, plan.recoater_end_mm)
        if not poses:
            raise HTTPException(400, "sweep range is empty (check start/span vs recoater travel)")
        app.state.center_sweep = {"poses": poses, "start_mm": float(start), "samples": []}
        ev("center_sweep_start", {"poses": poses, "start_mm": start})
        return {"active": True, "poses": poses, "start_mm": float(start), "samples": []}

    @app.get("/api/vision/center-sweep/session")
    def center_sweep_status() -> dict[str, Any]:
        sess = _center_sweep()
        if sess is None:
            return {"active": False, "poses": [], "start_mm": None, "samples": [], "done": False}
        return {"active": True, **sess, "done": len(sess["samples"]) >= len(sess["poses"])}

    @app.post("/api/vision/center-sweep/sample")
    async def center_sweep_sample(
        request: Request, recoater_mm: float = Query(...)
    ) -> dict[str, Any]:
        """Score one browser-captured overhead frame at ``recoater_mm``: detect the bore, record
        its radial offset from the frame center. ``found=false`` when no bore is detected."""
        sess = _center_sweep()
        if sess is None:
            raise HTTPException(409, "no center sweep in progress; start a session first")
        body = await request.body()
        if not body:
            raise HTTPException(400, "empty image body")
        import cv2

        arr = cv2.imdecode(np.frombuffer(body, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise HTTPException(400, "could not decode uploaded image")
        circle = detect_piston_circle(arr)
        offset = center_offset_px(arr)
        h, w = arr.shape[:2]
        sess["samples"].append({"recoater_mm": float(recoater_mm),
                                "offset_px": None if offset is None else float(offset)})
        return {
            "recoater_mm": float(recoater_mm),
            "found": circle is not None,
            "offset_px": None if offset is None else float(offset),
            "cx": None if circle is None else circle[0],
            "cy": None if circle is None else circle[1],
            "r": None if circle is None else circle[2],
            "image_size": [w, h],
        }

    @app.post("/api/vision/center-sweep/best")
    def center_sweep_best() -> dict[str, Any]:
        sess = _center_sweep()
        if sess is None:
            raise HTTPException(409, "no center sweep in progress")
        pts = [(s["recoater_mm"], s["offset_px"]) for s in sess["samples"]
               if s["offset_px"] is not None]
        if not pts:
            raise HTTPException(409, "no bore detected in any frame; re-run the sweep")
        result = best_center_pose(pts, sess["start_mm"])
        return {"pose_mm": result.pose_mm, "offset_px": result.offset_px,
                "improved": result.improved}

    @app.post("/api/vision/center-sweep/apply")
    def center_sweep_apply(body: CenterSweepApplyBody) -> dict[str, Any]:
        current = app.state.print_settings.to_dict()
        current["capture_recoater_mm"] = body.recoater_mm
        app.state.print_settings = PrintSettings.bounded(current, ctrl().limits)
        save_print_settings(root, app.state.print_settings)
        ev("center_sweep_apply", {"capture_recoater_mm": body.recoater_mm})
        return print_settings_payload()

    @app.post("/api/vision/center-sweep/cancel")
    def center_sweep_cancel() -> dict[str, Any]:
        app.state.center_sweep = None
        return {"active": False}

    @app.post("/api/vision/deactivate")
    def vision_deactivate() -> dict[str, Any]:
        """Force-release every camera source right now (turn all camera lights off).

        Stops the science capture worker and the overview streamer and closes their devices,
        then tears the services down so GET /api/vision/status reports inactive. Guarded end to
        end so a stuck worker or a close failure can never 500 this safety-release path."""
        vision = vision_service()
        if vision is not None:
            try:
                vision.stop()  # joins worker + closes the science device if open
            except Exception as exc:  # noqa: BLE001 - a stuck worker must not block release
                log.warning("vision service stop on deactivate failed (%s)", exc)
            app.state.vision = None

        streamer = overview_streamer()
        if streamer is not None:
            try:
                streamer.stop()  # stops grabber + closes the overview device if open
            except Exception as exc:  # noqa: BLE001 - guarded release
                log.warning("overview streamer stop on deactivate failed (%s)", exc)
            app.state.overview_streamer = None

        src = overview_src()
        if src is not None:
            try:
                src.close()  # belt-and-suspenders: explicit close even if streamer setup failed
            except Exception as exc:  # noqa: BLE001 - guarded release
                log.warning("overview source close on deactivate failed (%s)", exc)
            app.state.overview_source = None

        ev("vision_deactivated")
        return vision_status()

    @app.get("/api/vision/cameras")
    def vision_cameras() -> dict[str, Any]:
        return {
            "overview": dataclasses.asdict(camera_config.overview),
            "science": dataclasses.asdict(camera_config.science),
        }

    @app.get("/api/vision/settings")
    def vision_get_settings() -> dict[str, Any]:
        """Per-role camera settings (resolution/fps/format/exposure) from the current
        CameraConfig -- env/defaults with any persisted overrides already merged in."""
        return {
            "overview": _spec_to_settings(camera_config.overview),
            "science": _spec_to_settings(camera_config.science),
        }

    @app.put("/api/vision/settings")
    def vision_put_settings(body: CameraSettingsBody) -> dict[str, Any]:
        """Persist per-role camera-setting overrides (field-level merge) alongside the role map,
        then rebuild the CameraConfig so the change takes effect the next time a camera opens."""
        nonlocal camera_config
        overrides = load_camera_settings(vision_settings_path)
        for role, role_settings in (("overview", body.overview), ("science", body.science)):
            if role_settings is None:
                continue
            overrides.setdefault(role, {}).update(_settings_to_override(role_settings))
        save_camera_settings(vision_settings_path, overrides)
        camera_config = build_camera_config()
        return {
            "overview": _spec_to_settings(camera_config.overview),
            "science": _spec_to_settings(camera_config.science),
        }

    @app.delete("/api/vision/settings/{role}")
    def vision_reset_settings(role: str) -> dict[str, Any]:
        """Drop one role's saved overrides so it returns to the env/built-in defaults (the
        server half of "reset camera settings to default"). The other role is untouched."""
        nonlocal camera_config
        if role not in ("overview", "science"):
            raise HTTPException(400, "role must be overview or science")
        overrides = load_camera_settings(vision_settings_path)
        overrides.pop(role, None)
        save_camera_settings(vision_settings_path, overrides)
        camera_config = build_camera_config()
        return {
            "overview": _spec_to_settings(camera_config.overview),
            "science": _spec_to_settings(camera_config.science),
        }

    @app.get("/api/vision/usb-health")
    def vision_usb_health() -> dict[str, Any]:
        """Windows: are the cameras visible to Windows at all? Names a USB failure (code 43,
        cameras last seen at ...) that no browser permission can fix. {"supported": false}
        elsewhere."""
        return usb_camera_health()

    @app.get("/api/vision/devices")
    def vision_devices() -> dict[str, Any]:
        """Detected cameras (A7 auto-connect/quick-start) plus an overall camera-permission
        signal. Each device carries its currently RESOLVED role (via `resolve_roles` against the
        persisted map — `None` when not yet assigned), a best-effort live preview URL when that
        role's dedicated source is already open, and `has_frame` (whether `enumerate_devices`'s
        probe actually got a frame off it — never touches the science source directly here; I1:
        only the overview live-view stream is safe to share across concurrent readers).

        `camera_access` aggregates `has_frame` across every enumerated device (see
        `camera_access_state`): `"no_devices"` when nothing enumerated, `"denied"` when device(s)
        enumerated but none yielded a frame (the macOS Privacy & Security "not authorized"
        signature), `"ok"` otherwise -- this is what the quick-start UI shows in place of an
        empty/silent device list when the OS is simply blocking camera access.
        """
        try:
            enumerated = enumerator()
        except Exception as exc:  # noqa: BLE001 - enumeration must never fail the request
            log.warning("device enumeration failed (%s)", exc)
            enumerated = []
        access = camera_access_state(enumerated)  # over EVERY camera, ignored ones included
        enumerated = drop_ignored_devices(enumerated, load_ignored_cameras())
        mapping = load_role_map(vision_roles_path)
        resolved = resolve_roles(enumerated, mapping, camera_config)
        role_by_index = {spec.index: role for role, spec in resolved.items()}
        overview_active = overview_streamer() is not None
        devices: list[dict[str, Any]] = []
        for device in enumerated:
            # Only real external USB cameras are assignable — never show the built-in FaceTime or an
            # iPhone Continuity camera in the device list (they can't hold a role either).
            if not device.get("assignable", True):
                continue
            role = role_by_index.get(int(device["index"]))
            preview_url = (
                "/api/vision/overview/stream" if role == "overview" and overview_active else None
            )
            devices.append(
                {
                    "index": device.get("index"),
                    "stable_id": device.get("stable_id"),
                    "name": device.get("name"),
                    "role": role,
                    "preview_url": preview_url,
                    "has_frame": device.get("has_frame"),
                }
            )
        return {"devices": devices, "camera_access": access}

    @app.get("/api/vision/roles")
    def vision_get_roles() -> dict[str, str]:
        return load_role_map(vision_roles_path)

    @app.put("/api/vision/roles")
    def vision_put_roles(body: RoleMapBody) -> dict[str, Any]:
        """Persist the operator-confirmed stable_id->role map, then (re)open the mapped
        overview+science sources so the change takes effect immediately -- guarded end to end
        so a role pointed at a device that isn't currently plugged in can never crash the
        request or leave the app in a half-open state."""
        bad_roles = sorted(set(body.mapping.values()) - _VALID_ROLES)
        if bad_roles:
            raise HTTPException(
                400, f"invalid role value(s): {bad_roles!r} (must be in {sorted(_VALID_ROLES)!r})"
            )
        save_role_map(vision_roles_path, body.mapping)
        reopen_vision_sources()
        unresolved: list[str] = list(app.state.vision_unresolved_roles)
        return {"mapping": body.mapping, "roles_resolved": not unresolved, "unresolved": unresolved}

    def reopen_vision_sources() -> None:
        """Re-resolve roles, then (re)open the mapped overview+science sources -- guarded end to
        end so a role pointed at a device that isn't plugged in never crashes or half-opens."""
        resolved = app.state.vision_refresh_role_resolution()

        vision = vision_service()
        if vision is not None:
            try:
                vision.stop()
            except Exception as exc:  # noqa: BLE001 - a stuck worker must not block the reopen
                log.warning("vision service stop before reopen failed (%s)", exc)
        app.state.vision_open_science(resolved.get("science"))

        streamer = overview_streamer()
        if streamer is not None:
            try:
                streamer.stop()
            except Exception as exc:  # noqa: BLE001 - guarded reopen
                log.warning("overview streamer stop before reopen failed (%s)", exc)
        src = overview_src()
        if src is not None:
            try:
                src.close()
            except Exception as exc:  # noqa: BLE001 - guarded reopen
                log.warning("overview source close before reopen failed (%s)", exc)
        app.state.vision_open_overview(resolved.get("overview"))

    @app.get("/api/vision/avf-cameras")
    def vision_avf_cameras() -> dict[str, Any]:
        """macOS cameras with their STABLE AVFoundation unique ids (Phase-2 unattended capture).
        The operator picks the science camera's unique id from this list; empty on non-macOS."""
        cams = list_avf_cameras()
        return {
            "cameras": [
                {"index": c.index, "name": c.name, "unique_id": c.unique_id} for c in cams
            ],
            "science_uid": load_science_uid(),
            "ignored_uids": load_ignored_cameras(),
            "ignored_names": ignored_names_now(),
        }

    @app.get("/api/vision/ignored-cameras")
    def vision_get_ignored_cameras() -> dict[str, list[str]]:
        """The ignore list plus the names the browser pickers may hide by label (a name shared
        with a camera that is NOT ignored -- one of two identical ELPs -- is withheld)."""
        return {"unique_ids": load_ignored_cameras(), "names": ignored_names_now()}

    @app.put("/api/vision/ignored-cameras")
    def vision_put_ignored_cameras(body: dict[str, Any]) -> dict[str, list[str]]:
        """Set the perpetually-ignored camera list (AVFoundation unique ids). Idempotent: replaces
        the whole list, so the UI toggles by sending the new set. De-duplicated, strings only."""
        raw = body.get("unique_ids")
        if not isinstance(raw, list) or not all(isinstance(u, str) for u in raw):
            raise HTTPException(400, "unique_ids must be a list of strings")
        uids = list(dict.fromkeys(u for u in raw if u))  # de-dup, drop empties, keep order
        science_uid = load_science_uid()
        if science_uid is not None and science_uid in uids:
            raise HTTPException(400, "clear the science binding before ignoring that camera")
        cams = list_avf_cameras()
        entries = with_names(uids, cams, load_ignored(ignored_cameras_path))
        save_ignored(ignored_cameras_path, entries)
        reopen_vision_sources()  # drop a now-ignored camera from any role it held
        return {"unique_ids": uids, "names": exposed_names(entries, cams)}

    @app.get("/api/vision/science-uid")
    def vision_get_science_uid() -> dict[str, str | None]:
        return {"unique_id": load_science_uid()}

    @app.put("/api/vision/science-uid")
    def vision_put_science_uid(body: dict[str, Any]) -> dict[str, str | None]:
        """Set (or clear, with null) the science camera's AVFoundation unique id and reopen the
        science source so unattended server captures grab the RIGHT camera by that stable id."""
        uid = body.get("unique_id")
        if uid is not None and (not isinstance(uid, str) or not uid.strip()):
            raise HTTPException(400, "unique_id must be a non-empty string or null")
        if uid is not None and uid in load_ignored_cameras():
            raise HTTPException(400, "that camera is ignored -- un-ignore it first")
        science_uid_path.write_text(json.dumps({"unique_id": uid}))
        vision = vision_service()
        if vision is not None:
            try:
                vision.stop()
            except Exception as exc:  # noqa: BLE001 - a stuck worker must not block the reopen
                log.warning("vision stop before science-uid reopen failed (%s)", exc)
        resolved = app.state.vision_refresh_role_resolution()
        app.state.vision_open_science(resolved.get("science"))
        return {"unique_id": load_science_uid()}

    @app.get("/api/vision/board")
    def vision_board(
        fmt: str = Query("svg", alias="format"),
        kind: str = "charuco",
        preset: str | None = None,
        squares_x: int | None = None,
        squares_y: int | None = None,
        square_mm: float | None = None,
        marker_mm: float | None = None,
        dict_name: str | None = Query(None, alias="dict"),
        engrave_black: bool = True,
        label: bool = True,
        cut_outline: bool = True,
        scale_bar: bool = True,
        cut_diameter_mm: float | None = None,
    ) -> Response:
        """Generate a TRUE-VECTOR ChArUco calibration board (SVG or DXF) for laser engraving.

        Each black (or white) area is one filled shape; ``scale_bar`` adds a round-length
        caliper bar so the engraved board's true size can be checked. ``cut_diameter_mm`` > 0
        cuts the board as a circle of that diameter (for a round build cylinder), 0 as the
        rectangle; omitted, the preset's default applies (``small_cylinder``: a 98.5 mm circle).

        Either a named ``preset`` (with optional explicit field overrides) or an explicit
        ``squares_x``/``squares_y``/``square_mm``/``marker_mm`` set must be supplied. With no
        ``dict``, the smallest 4x4 ArUco dictionary with enough markers for the grid is used; an
        explicit ``dict`` that is too small is a 400. The dictionary used is returned in the
        ``X-Board-Dict`` header. Returns the file with the right content-type + an attachment
        download name; 400 on bad params (never 500).
        """
        if kind != "charuco":
            raise HTTPException(400, "only kind=charuco is supported")
        if fmt not in ("svg", "dxf"):
            raise HTTPException(400, "format must be 'svg' or 'dxf'")

        import cv2

        try:
            if preset is not None:
                overrides: dict[str, Any] = {}
                if squares_x is not None:
                    overrides["squares_x"] = squares_x
                if squares_y is not None:
                    overrides["squares_y"] = squares_y
                if square_mm is not None:
                    overrides["square_length_mm"] = square_mm
                if marker_mm is not None:
                    overrides["marker_length_mm"] = marker_mm
                spec = resolve_preset(preset, **overrides)
                filename_base = preset
            else:
                if squares_x is None or squares_y is None or square_mm is None or marker_mm is None:
                    raise HTTPException(
                        400,
                        "provide a preset or all of squares_x, squares_y, square_mm, marker_mm",
                    )
                spec = BoardSpec(
                    kind="charuco",
                    squares_x=squares_x,
                    squares_y=squares_y,
                    square_length_mm=square_mm,
                    marker_length_mm=marker_mm,
                )
                filename_base = f"charuco_{squares_x}x{squares_y}"
        except KeyError as exc:
            raise HTTPException(400, f"unknown preset: {preset!r}") from exc

        # I-1: validate the FINAL resolved spec BEFORE any cv2 board construction -- a 1-wide
        # grid, an unbounded grid, or a bogus/too-small dictionary must never reach cv2.
        try:
            if dict_name is None:
                spec = with_auto_dict(spec)
            else:
                spec = dataclasses.replace(spec, aruco_dict=dict_name)
            validate_charuco_spec(spec)
        except BoardSpecError as exc:
            raise HTTPException(400, f"invalid board spec: {exc}") from exc

        polarity = "black" if engrave_black else "white"
        if cut_diameter_mm is None and preset is not None:
            cut_diameter_mm = PRESET_CUT_DIAMETER_MM.get(preset)
        try:
            if fmt == "svg":
                content: str | bytes = generate_charuco_svg(
                    spec,
                    engrave_black=engrave_black,
                    label=label,
                    cut_outline=cut_outline,
                    scale_bar=scale_bar,
                    cut_diameter_mm=cut_diameter_mm,
                )
                media_type = "image/svg+xml"
            else:
                content = generate_charuco_dxf(
                    spec,
                    engrave_black=engrave_black,
                    label=label,
                    cut_outline=cut_outline,
                    scale_bar=scale_bar,
                    cut_diameter_mm=cut_diameter_mm,
                )
                media_type = "application/dxf"
        # SystemError: cv2 signals some bad board inputs this way (last-resort; validation above
        # is what keeps them away from cv2, since the process can be unstable afterwards).
        except (ValueError, AttributeError, TypeError, SystemError, cv2.error) as exc:
            raise HTTPException(400, f"invalid board spec: {exc}") from exc
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{filename_base}_{polarity}.{fmt}"'
                ),
                BOARD_DICT_HEADER: spec.aruco_dict,
            },
        )

    def _archive(calib: Calibration) -> None:
        """Keep a manual calibration in the history too (no report or photos)."""
        try:
            archive_calibration(root, calib)
        except (OSError, ValueError) as exc:
            log.warning("could not archive calibration %s: %s", calib.version, exc)

    @app.post("/api/vision/calibrate")
    def vision_calibrate(body: VisionCalibrateBody) -> dict[str, Any]:
        raster_problem = bed_raster_error(body.mm_per_px, body.bed_extent_mm)
        if raster_problem is not None:
            raise HTTPException(400, raster_problem)
        # Bed correspondence points (raw image px <-> world mm on the bed plane).
        bed_image_pts = np.asarray(body.image_points, dtype=float)
        bed_world_pts = np.asarray(body.world_points_mm, dtype=float)
        version = datetime.now(UTC).strftime("cal-%Y%m%dT%H%M%SZ")

        k_matrix: np.ndarray | None = None
        dist_coeffs: np.ndarray | None = None
        image_size: tuple[int, int] | None = None
        intrinsics_rms: float | None = None

        # Coordinate contract: when intrinsics are provided, the bed homography MUST be built on
        # UNDISTORTED image points, so it composes with the runtime `undistort_image -> warp_to_bed`
        # path (Calibration.H is defined on undistorted-image coordinates). Without intrinsics, keep
        # the homography-only behavior on raw points (back-compat, camera_matrix=None).
        if body.intrinsics is not None:
            image_size = (int(body.intrinsics.image_size[0]), int(body.intrinsics.image_size[1]))
            object_points = [
                np.asarray(v.object_points, dtype=float) for v in body.intrinsics.views
            ]
            view_image_points = [
                np.asarray(v.image_points, dtype=float) for v in body.intrinsics.views
            ]
            k_matrix, dist_coeffs, intrinsics_rms = calibrate_intrinsics(
                object_points, view_image_points, image_size
            )
            bed_img_for_h = undistort_points(bed_image_pts, k_matrix, dist_coeffs)
        else:
            bed_img_for_h = bed_image_pts

        h_matrix = compute_homography(bed_img_for_h, bed_world_pts)
        err = reprojection_error(h_matrix, bed_img_for_h, bed_world_pts)

        validation: dict[str, Any] | None = None
        if body.validation is not None:
            val_image_pts = np.asarray(body.validation.image_points, dtype=float)
            val_world_pts = np.asarray(body.validation.world_points_mm, dtype=float)
            if k_matrix is not None and dist_coeffs is not None:
                val_image_pts = undistort_points(val_image_pts, k_matrix, dist_coeffs)
            measured_mm = apply_homography(h_matrix, val_image_pts)
            validation = validate_dimensions(val_world_pts, measured_mm)

        calib = Calibration(
            H=h_matrix,
            mm_per_px=body.mm_per_px,
            bed_extent_mm=body.bed_extent_mm,
            version=version,
            reprojection_error=err,
            camera_matrix=k_matrix,
            dist_coeffs=dist_coeffs,
            distortion_model="opencv-5",
            image_size=image_size,
            validation=validation or {},
        )
        save_calibration(vision_calibration_path, calib)
        _archive(calib)
        vision = vision_service()
        if vision is not None:
            vision.set_calibration(calib)
        return {
            "calibration_version": version,
            "reprojection_error": err,
            "intrinsics_rms": intrinsics_rms,
            "validation": validation,
            "corrected": k_matrix is not None,
        }

    # ---- guided calibration-capture session (A6b) ------------------------------------------
    def _calib_session_state() -> dict[str, Any]:
        spec: BoardSpec | None = app.state.calib_session_spec
        views: list[BoardDetection] = app.state.calib_session_views
        size = app.state.calib_session_image_size
        return {
            "n_views": len(views),
            "image_size": list(size) if size is not None else None,
            "spec": dataclasses.asdict(spec) if spec is not None else None,
            "ready": len(views) >= _MIN_CALIB_VIEWS,
            "coverage": dataclasses.asdict(coverage(app.state.calib_session_cov)),
        }

    @app.post("/api/vision/calibrate/session")
    def vision_calibrate_session_start(body: CalibSessionBody) -> dict[str, Any]:
        """Start/reset a guided calibration-capture session. Clears accumulated views.

        A ChArUco board is validated first (grid >= 2 squares per side, marker < square, a
        dictionary big enough for the markers): cv2 can take the process down on a 1-wide board.
        """
        spec = _board_spec(body.spec) if body.spec is not None else _DEFAULT_CALIB_SPEC
        if spec.kind == "charuco":
            try:
                validate_charuco_spec(spec)
            except BoardSpecError as exc:
                raise HTTPException(400, f"invalid board: {exc}") from exc
        app.state.calib_session_spec = spec
        app.state.calib_session_views = []
        app.state.calib_session_image_size = None
        app.state.calib_session_cov = []
        return _calib_session_state()

    @app.get("/api/vision/calibrate/session")
    def vision_calibrate_session_get() -> dict[str, Any]:
        return _calib_session_state()

    def _accumulate_calibration_view(image: np.ndarray, spec: BoardSpec) -> dict[str, Any]:
        """Detect the session board in one frame and, if found, accumulate it. Shared by the
        server-grab and browser-upload capture endpoints so both feed calibration identically.
        Never raises on a blank/board-less frame: reports ``{captured: false, reason}``.
        All photos of a session must be ONE size: intrinsics are fitted at a single resolution."""
        size = (int(image.shape[1]), int(image.shape[0]))
        first = app.state.calib_session_image_size
        if first is not None and tuple(first) != size:
            return {
                "captured": False,
                "reason": (
                    f"photo size {size[0]}x{size[1]} differs from this session's earlier photos "
                    f"({first[0]}x{first[1]}); keep the science camera at one resolution, or "
                    "start a new session"
                ),
            }
        detection = detect_board(image, spec)
        if detection is None:
            return {"captured": False, "reason": "no board detected in frame"}
        views: list[BoardDetection] = app.state.calib_session_views
        views.append(detection)
        app.state.calib_session_image_size = (int(image.shape[1]), int(image.shape[0]))
        # Coverage descriptor for capture guidance: where in the frame + how tilted this view is.
        centroid = np.asarray(detection.image_points, float).reshape(-1, 2).mean(axis=0)
        app.state.calib_session_cov.append({
            "centroid_px": (float(centroid[0]), float(centroid[1])),
            "tilt_deg": view_tilt_deg(detection.image_points, detection.object_points),
            "image_size": (int(image.shape[1]), int(image.shape[0])),
            "corners_px": np.asarray(detection.image_points, float).reshape(-1, 2).tolist(),
        })
        return {
            "captured": True,
            "count": len(views),
            "corners_found": int(len(detection.image_points)),
        }

    @app.post("/api/vision/calibrate/capture")
    def vision_calibrate_capture() -> dict[str, Any]:
        """Grab one fresh frame from the SERVER science camera and accumulate it. Kept for setups
        with a resolvable server camera; the UI uses ``/capture-upload`` (browser frame) so
        calibration shares the same source as the print-time captures. Never raises on a board-less
        frame: reports ``{captured: false, reason}``."""
        spec: BoardSpec | None = app.state.calib_session_spec
        if spec is None:
            raise HTTPException(400, "no active calibration session; start one first")
        vision = vision_service()
        if vision is None:
            raise HTTPException(503, "no science camera available")
        try:
            frame = vision.grab_once()  # on-demand: open -> grab -> close, never held open
        except Exception as exc:  # noqa: BLE001 - a grab failure must not 500 the capture flow
            return {"captured": False, "reason": f"frame grab failed: {exc}"}
        return _accumulate_calibration_view(frame.image, spec)

    @app.post("/api/vision/calibrate/capture-upload")
    async def vision_calibrate_capture_upload(request: Request) -> dict[str, Any]:
        """Browser-side calibration capture: the operator grabs the science still from its ASSIGNED
        deviceId (reliable on macOS, unlike the server's cv2 index) and POSTs the encoded image as
        the raw body. Detection + accumulation run on the UPLOADED frame, so the intrinsics/bed
        homography are fit from the SAME getUserMedia source the print-time science captures use —
        and no server camera is needed (removes the macOS "no science camera" 503)."""
        spec: BoardSpec | None = app.state.calib_session_spec
        if spec is None:
            raise HTTPException(400, "no active calibration session; start one first")
        body = await request.body()
        if not body:
            raise HTTPException(400, "empty image body")
        import cv2

        arr = cv2.imdecode(np.frombuffer(body, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise HTTPException(400, "could not decode uploaded image")
        return _accumulate_calibration_view(arr, spec)

    @app.post("/api/vision/calibrate/finalize")
    def vision_calibrate_finalize(body: CalibFinalizeBody) -> dict[str, Any]:
        """Compute intrinsics from the accumulated views + a bed homography on UNDISTORTED
        points, persist the calibration, and hot-swap it onto the live capture worker."""
        import cv2

        spec: BoardSpec | None = app.state.calib_session_spec
        if spec is None:
            raise HTTPException(400, "no active calibration session; start one first")
        raster_problem = bed_raster_error(body.mm_per_px, body.bed_extent_mm)
        if raster_problem is not None:
            raise HTTPException(400, raster_problem)
        views: list[BoardDetection] = app.state.calib_session_views
        if not views:
            raise HTTPException(400, "no calibration views captured; capture a board first")

        # Resolve the bed-plane correspondence BEFORE the heavy intrinsics compute.
        if body.use_last_capture_as_bed:
            last = views[-1]
            bed_image_pts = np.asarray(last.image_points, dtype=float)
            bed_world_pts = np.asarray(last.object_points, dtype=float)[:, :2]
        elif body.bed_image_points is not None and body.bed_world_points_mm is not None:
            bed_image_pts = np.asarray(body.bed_image_points, dtype=float)
            bed_world_pts = np.asarray(body.bed_world_points_mm, dtype=float)
        else:
            raise HTTPException(
                400,
                "no bed view: set use_last_capture_as_bed or provide bed_image_points + "
                "bed_world_points_mm",
            )

        image_size_raw = body.image_size or app.state.calib_session_image_size
        if image_size_raw is None:
            raise HTTPException(400, "unknown image size; capture at least one frame first")
        image_size = (int(image_size_raw[0]), int(image_size_raw[1]))

        try:
            k_matrix, dist_coeffs, intrinsics_rms = calibrate_intrinsics_boards(
                views, spec, image_size
            )
        except (cv2.error, ValueError) as exc:
            raise HTTPException(400, f"intrinsics calibration failed: {exc}") from exc

        bed_img_for_h = undistort_points(bed_image_pts, k_matrix, dist_coeffs)
        h_matrix = compute_homography(bed_img_for_h, bed_world_pts)
        err = reprojection_error(h_matrix, bed_img_for_h, bed_world_pts)

        version = datetime.now(UTC).strftime("cal-%Y%m%dT%H%M%SZ")
        calib = Calibration(
            H=h_matrix,
            mm_per_px=body.mm_per_px,
            bed_extent_mm=body.bed_extent_mm,
            version=version,
            reprojection_error=err,
            camera_matrix=k_matrix,
            dist_coeffs=dist_coeffs,
            distortion_model="opencv-5",
            image_size=image_size,
            validation={},
        )
        save_calibration(vision_calibration_path, calib)
        _archive(calib)
        vision = vision_service()
        if vision is not None:
            vision.set_calibration(calib)
        return {
            "corrected": True,
            "intrinsics_rms": intrinsics_rms,
            "reprojection_error": err,
            "calibration_version": version,
            "n_views": len(views),
            "image_size": [image_size[0], image_size[1]],
        }

    # ---- checkerboard-validation mode --------------------------------------------------------
    @app.post("/api/vision/validate")
    def vision_validate(body: VisionValidateBody) -> dict[str, Any]:
        """Validate dimensional accuracy against a certified checkerboard (protocol §5).

        Maps detected corners to bed-mm via point correspondences (undistort_points ->
        apply_homography on the CURRENT calibration, never off the warped raster), rigidly
        aligns (rotation + translation, NO scale) the measured points onto the known grid so
        residuals are not dominated by placement offset, then scores with validate_dimensions.
        A SEPARATE scale_bias (measured mean pitch / certified pitch) is returned so a scale
        error — which the no-scale fit deliberately does not absorb — is still caught.
        """
        vision = vision_service()
        calib: Calibration | None = vision.calibration if vision is not None else None
        if calib is None:
            raise HTTPException(400, "no calibration loaded; calibrate before validating")

        spec = _board_spec(body.spec)
        if spec.kind != "checkerboard":
            raise HTTPException(400, "validate requires a checkerboard spec")
        if spec.square_size_mm <= 0:
            raise HTTPException(400, "spec.square_size_mm must be > 0")
        if body.square_size_mm <= 0:
            raise HTTPException(400, "square_size_mm (certified pitch) must be > 0")

        if vision is None:
            raise HTTPException(503, "no science camera available")
        try:
            frame = vision.grab_once()  # on-demand: open -> grab -> close, never held open
        except Exception as exc:  # noqa: BLE001 - a grab failure must not 500 the request
            raise HTTPException(400, f"frame grab failed: {exc}") from exc
        result = _score_checkerboard_mm(frame.image, spec, body.square_size_mm, calib)
        result.pop("_viz", None)
        return result

    def _score_checkerboard_mm(
        image: np.ndarray, spec: BoardSpec, certified_mm: float, calib: Calibration,
        target_mm: float = 0.05,
    ) -> dict[str, Any]:
        """Score a checkerboard image against its certified pitch through the CURRENT calibration:
        corners -> undistort -> bed-mm homography -> rigid (no-scale) align onto the known grid ->
        residuals (mm). A separate scale_bias catches a pure scale error the no-scale fit ignores.
        ``passed`` is advisory vs ``target_mm`` (the ±0.05 mm band).

        The board may be only PARTLY visible (detect_chessboard_partial): known positions are the
        detected grid indices x the certified pitch. Only corners inside the calibration's
        ``provenance.valid_region_mm`` are scored; an older calibration without it scores every
        corner and says the area is unknown."""
        mismatch = calibration_size_mismatch(image, calib)
        if mismatch is not None:  # scoring it would validate a calibration prints never use
            raise HTTPException(400, f"validation {mismatch}")
        found = detect_chessboard_partial(image, min_cols=min(5, spec.cols or 5),
                                          min_rows=min(5, spec.rows or 5))
        if found is None:
            raise HTTPException(400, "checkerboard not detected in frame")
        img_pts, grid = found
        raw_px = np.asarray(img_pts, float).reshape(-1, 2).copy()
        if calib.camera_matrix is not None:
            dist = calib.dist_coeffs if calib.dist_coeffs is not None else np.zeros(5)
            img_pts = undistort_points(img_pts, calib.camera_matrix, dist)
        measured_mm = apply_homography(calib.H, img_pts)
        known_mm = grid * certified_mm
        # The detector may number the grid mirrored relative to the bed; a rigid (no-reflection)
        # fit onto a mirrored grid would be garbage, so match the handedness first.
        lin, *_ = np.linalg.lstsq(np.column_stack([known_mm, np.ones(len(known_mm))]),
                                  measured_mm, rcond=None)
        if np.linalg.det(lin[:2, :2]) < 0:
            known_mm = known_mm * np.array([-1.0, 1.0])
        region = calib.provenance.get("valid_region_mm") if calib.provenance else None
        area_known = bool(region)
        n_outside = 0
        keep = np.ones(len(measured_mm), bool)
        if area_known:
            poly = np.asarray(region, np.float32).reshape(-1, 1, 2)
            import cv2

            keep = np.array([cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0
                             for x, y in measured_mm], bool)
            n_outside = int((~keep).sum())
            if int(keep.sum()) == 0:
                raise HTTPException(400, (
                    f"no chessboard corners inside the calibrated area ({n_outside} found "
                    "outside it) — move the chessboard to where the calibration board was"))
            if int(keep.sum()) < 4:
                raise HTTPException(400, (
                    f"only {int(keep.sum())} chessboard corners inside the calibrated area "
                    "(need 4) — move the chessboard to where the calibration board was"))
            measured_mm, known_mm = measured_mm[keep], known_mm[keep]
        r_mat, t_vec = rigid_transform_2d(measured_mm, known_mm)
        aligned_mm = measured_mm @ r_mat.T + t_vec
        scored = validate_dimensions(known_mm, aligned_mm)
        free = np.linalg.norm(similarity_residuals(measured_mm, known_mm), axis=1)
        errors = np.linalg.norm(aligned_mm - known_mm, axis=1)
        return {
            "scale_free_rms_mm": float(np.sqrt((free ** 2).mean())),
            "scale_free_max_mm": float(free.max()),
            # for the annotated photo (popped before the response)
            "_viz": {"raw_px": raw_px, "scored": keep,
                     "predicted_mm": (known_mm - t_vec) @ r_mat, "error_mm": errors,
                     "region": region},
            "rms_mm": scored["rms_mm"],
            "max_mm": scored["max_mm"],
            "per_point": scored["points"],
            "scale_bias": _grid_scale_bias(known_mm, measured_mm, certified_mm),
            "n_points": int(len(known_mm)),
            "n_outside": n_outside,
            "area_known": area_known,
            "area_note": ("scored inside the calibrated area" if area_known
                          else "calibrated area unknown (older calibration): every corner scored"),
            "target_mm": target_mm,
            "passed": bool(scored["max_mm"] <= target_mm),
            "image_size": [int(image.shape[1]), int(image.shape[0])],
        }

    def _store_validation(
        image: np.ndarray, calib: Calibration, result: dict[str, Any], viz: dict[str, Any],
        target_mm: float, certified_mm: float,
    ) -> tuple[str, str]:
        """Keep every validation (annotated photo, the photo as taken, result) under its
        calibration version; returns the (annotated, raw) photo URLs.
        ``experiments/validations/<version>/<UTC stamp>/``."""
        import cv2

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        folder = root / "validations" / _safe_name(calib.version) / stamp
        summary = [
            f"{'PASS' if result['passed'] else 'FAIL'}: worst {result['max_mm']:.3f} mm, "
            f"RMS {result['rms_mm']:.3f} mm (target {target_mm:g} mm)",
            f"scale bias {result['scale_bias']:.4f}; with scale removed: RMS "
            f"{result['scale_free_rms_mm']:.3f} mm, worst {result['scale_free_max_mm']:.3f} mm",
            "green <= target, amber <= 2x, red > 2x, grey = outside calibrated area",
        ]
        img = annotate_validation(image, raw_px=viz["raw_px"], scored=viz["scored"],
                                  predicted_mm=viz["predicted_mm"], error_mm=viz["error_mm"],
                                  target_mm=target_mm, calib=calib, region=viz["region"],
                                  summary=summary)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(folder / "annotated.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 88])
            # The plate as photographed, unmarked: for reports (Matt, 2026-10-26).
            cv2.imwrite(str(folder / "raw.jpg"), image, [cv2.IMWRITE_JPEG_QUALITY, 92])
            (folder / "result.json").write_text(json.dumps({
                "calibration_version": calib.version, "validated_at": stamp,
                "certified_mm": certified_mm,
                **{k: v for k, v in result.items() if k != "per_point"},
            }, default=float), encoding="utf-8")
        except OSError as exc:
            log.warning("could not store the validation: %s", exc)
        url = f"/api/vision/validations/{_safe_name(calib.version)}/{stamp}"
        return f"{url}/annotated.jpg", f"{url}/raw.jpg"

    @app.get("/api/vision/validations/{version}/{stamp}/{name}.jpg")
    def vision_validation_image(version: str, stamp: str, name: str) -> FileResponse:
        if name not in ("annotated", "raw") or not (
                _SAFE_NAME.match(version) and _SAFE_NAME.match(stamp)):
            raise HTTPException(404, "not found")
        f = root / "validations" / version / stamp / f"{name}.jpg"
        if not f.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/vision/validate/scale-upload")
    async def vision_validate_scale_upload(
        request: Request,
        certified_mm: float = Query(...),
        # Optional since 0.16.0: the visible part of the board is found without a corner count.
        cols: int = Query(default=0),
        rows: int = Query(default=0),
        square_size_mm: float = Query(default=0.0),
        target_mm: float = Query(default=0.05),
    ) -> dict[str, Any]:
        """Browser-image scale validation: the operator captures the chessboard via getUserMedia and
        POSTs the encoded image (raw body); scored against the current calibration in world-mm. Same
        source as the print-time captures (fixes the server-grab frame-source mismatch)."""
        vision = app.state.vision
        calib = vision.calibration if vision is not None else load_calibration(
            vision_calibration_path
        )
        if calib is None:
            raise HTTPException(400, "no calibration loaded; calibrate before validating")
        if certified_mm <= 0 or not math.isfinite(certified_mm):
            raise HTTPException(400, "certified_mm (the measured square pitch) must be > 0")
        if cols < 0 or rows < 0:
            raise HTTPException(400, "cols and rows must be >= 0 (0 = find the visible part)")
        body = await request.body()
        if not body:
            raise HTTPException(400, "empty image body")
        import cv2

        arr = cv2.imdecode(np.frombuffer(body, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise HTTPException(400, "could not decode uploaded image")
        spec = BoardSpec(kind="checkerboard", cols=cols, rows=rows,
                         square_size_mm=square_size_mm if square_size_mm > 0 else certified_mm)
        result = _score_checkerboard_mm(arr, spec, certified_mm, calib, target_mm)
        viz = result.pop("_viz")
        result["annotated_url"], result["raw_url"] = _store_validation(
            arr, calib, result, viz, target_mm, certified_mm)
        # Persist trust keyed to this calibration version, so the analysis can tell validated apart.
        save_validation(
            root / ".vision_validation.json",
            calib.version,
            {"max_mm": result["max_mm"], "rms_mm": result["rms_mm"],
             "passed": result["passed"], "target_mm": target_mm,
             "scale_bias": result["scale_bias"]},
        )
        return result

    # ---- even lighting (flat field) ----------------------------------------------------------
    def _decode_photo(body: bytes) -> np.ndarray:
        import cv2

        arr = cv2.imdecode(np.frombuffer(body, dtype=np.uint8), cv2.IMREAD_COLOR) if body else None
        if arr is None:
            raise HTTPException(400, "could not decode uploaded image")
        return arr

    def _flat_field_idle() -> None:
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a print is running: changing the lighting correction now "
                                     "would make its photos differ between layers")

    @app.get("/api/vision/flat-field")
    def get_flat_field() -> dict[str, Any]:
        ff = load_flat_field(flat_field_path)
        return {"flat_field": ff.summary() if ff else None}

    @app.post("/api/vision/flat-field")
    async def make_flat_field(request: Request) -> dict[str, Any]:
        """Learn the lighting correction from a photo (raw body) of a blank surface."""
        _flat_field_idle()
        body = await request.body()
        version = datetime.now(UTC).strftime("flat-%Y%m%dT%H%M%SZ")
        try:  # worker thread: see science_capture
            ff = await run_in_threadpool(lambda: build_flat_field(_decode_photo(body), version))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        save_flat_field(flat_field_path, ff)
        ev("flat_field_saved", ff.summary())
        return {"flat_field": ff.summary()}

    @app.post("/api/vision/flat-field/check")
    async def check_flat_field(request: Request) -> dict[str, Any]:
        """How even a NEW photo of the blank surface is, before and after the saved correction."""
        ff = load_flat_field(flat_field_path)
        if ff is None:
            raise HTTPException(409, "no lighting correction saved")
        body = await request.body()

        def measure() -> dict[str, Any]:
            photo = _decode_photo(body)
            fixed, skipped = apply_flat_field(photo, ff)
            if skipped:
                raise HTTPException(400, skipped)
            return {"before": round(unevenness(photo), 4), "after": round(unevenness(fixed), 4)}

        return await run_in_threadpool(measure)

    @app.delete("/api/vision/flat-field")
    def remove_flat_field() -> dict[str, Any]:
        _flat_field_idle()
        flat_field_path.unlink(missing_ok=True)
        ev("flat_field_removed", {})
        return {"flat_field": None}

    @app.get("/api/vision/captures")
    def vision_captures(run: str) -> list[dict[str, Any]]:
        target = _run_dir_opt(run)  # local or a mounted drive; None -> no run yet -> empty list
        records = read_manifest(target) if target is not None else []
        for record in records:
            registered = record.get("registered")
            if isinstance(registered, str) and registered:
                record["url"] = _vision_file_url(run, registered)
                record["sidecar_url"] = _vision_file_url(run, _sidecar_rel_path(registered))
        return records

    @app.post("/api/vision/science/client-heartbeat")
    def science_client_heartbeat() -> dict[str, Any]:
        """The browser science-capture client pings this while it's mounted and ready to capture.
        While the heartbeat is fresh, the server SKIPS its own cv2 grab on each capture mark (the
        client captures from the right camera instead). On non-macOS systems a lapse after ~8s lets
        the server resume; macOS never falls back to an ambiguous OS camera index."""
        app.state.science_client_until = time.monotonic() + 8.0
        return {"ok": True, "until_s": 8.0}

    @app.post("/api/vision/science/client-fallback")
    def science_client_fallback(seq: int = Query(...)) -> dict[str, Any]:
        """Hand a capture back to the server when a browser that had claimed ownership can no
        longer produce a frame. The sequence guard prevents a delayed browser failure from
        recapturing a newer layer or stage."""
        capture = getattr(app.state, "capture_request", None)
        if not isinstance(capture, dict) or int(capture.get("seq", -1)) != seq:
            raise HTTPException(409, "capture request is no longer current")
        if rec().current_run_dir is None:
            raise HTTPException(409, "no active recording run")
        if server_science_fallback_blocked or vision_service() is None:
            # Nobody else can take it: release the print from the capture pose, then refuse.
            app.state.mark_capture_settled(capture.get("layer"), capture.get("stage"))
        if server_science_fallback_blocked:
            raise HTTPException(
                503,
                "server science fallback is disabled on macOS because camera indexes can open "
                "FaceTime or Continuity Camera; the assigned USB camera must capture in-browser",
            )
        vision = vision_service()
        if vision is None:
            raise HTTPException(503, "science capture service is not running")
        stage = str(capture.get("stage", ""))
        if label_to_stage(f"capture:{stage}") is None:
            raise HTTPException(400, "invalid capture stage")
        app.state.science_client_until = 0.0
        vision.on_event(
            f"capture:{stage}",
            {
                "layer": capture.get("layer"),
                "print_layer": capture.get("cad_layer"),
                "host_timestamp_ns": time.time_ns(),
            },
        )
        return {"queued": True}

    @app.post("/api/vision/science/capture")
    async def science_capture(
        request: Request,
        layer: int = Query(...),
        stage: str = Query(...),
        cad_layer: int | None = Query(default=None),
        camera: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """CLIENT-side science capture: the browser grabs the still from the ASSIGNED science camera
        (opened by its deviceId — reliable on macOS, unlike the server's cv2 device index) and POSTs
        the encoded image as the raw body. The operator decodes it and stores it through the same
        path as a server grab, enriching job + axis positions server-side (the browser can't read
        the recoater position). Query: layer (absolute), stage, cad_layer (printing index),
        camera (JSON: the locked settings the browser read back; see vision/still_check.py).
        Answers with any warnings."""
        if stage not in ("pre_jet", "post_jet", "post_heat"):
            raise HTTPException(400, f"bad stage {stage!r}")
        # Browser device assignments are independent of server camera discovery. Saving an
        # already captured image needs a run and calibration, not an open server camera.
        vision = app.state.vision
        calibration = vision.calibration if vision is not None else load_calibration(
            vision_calibration_path
        )
        # The plan being printed (else the saved one): flipped stills are stored uncalibrated and
        # their motor positions are labelled by role.
        shot_plan = printer().plan or app.state.print_settings
        calibration = calibration_for_layout(shot_plan, calibration)
        body = await request.body()
        if not body:
            raise HTTPException(400, "empty image body")
        # On a worker thread: a full-size lossless save takes seconds, and on the event loop it
        # froze every other request, the on-screen E-STOP included.
        def save() -> dict[str, Any]:
            import cv2

            arr = cv2.imdecode(np.frombuffer(body, dtype=np.uint8), cv2.IMREAD_COLOR)
            if arr is None:
                raise HTTPException(400, "could not decode uploaded image")
            if not image_has_usable_content(arr):
                raise HTTPException(422, "uploaded science image is blank or near-uniform")
            truncated = frame_truncation(arr, order="bgr")  # cv2.imdecode -> BGR
            if truncated:
                raise HTTPException(422, f"uploaded science image: {truncated}")
            job = app.state.job.to_dict() if app.state.job is not None else {}
            axis: dict[str, float] = {}
            try:
                ctrl = getattr(app.state, "controller", None)
                tel = ctrl.snapshot().get("telemetry") if ctrl is not None else None
                if tel and tel.get("positions"):
                    names = axis_labels(shot_plan)
                    axis = {names.get(int(k), str(k)): float(v)
                            for k, v in tel["positions"].items()}
            except Exception:  # noqa: BLE001 - axis positions are best-effort metadata
                axis = {}
            run_dir = rec().current_run_dir
            if run_dir is None:
                raise HTTPException(409, "no active recording run to store the capture under")
            review = review_still(arr, parse_camera_report(camera), run_dir, stage)
            mismatch = calibration_size_mismatch(arr, calibration) if calibration else None
            if mismatch:
                review["warnings"].append({"code": "size_mismatch", "text": mismatch})
            paths = store_uploaded(
                arr, run_dir=run_dir, calibration=calibration, review=review,
                flat_field=load_flat_field(flat_field_path),
                layer=layer, stage=stage, cad_layer=cad_layer, axis_positions=axis, job=job,
            )
            if paths is None:
                raise HTTPException(409, "no active recording run to store the capture under")
            app.state.mark_capture_settled(layer, stage)
            return {"stored": True, "warnings": review["warnings"]}

        return await run_in_threadpool(save)

    @app.post("/api/vision/overview/capture")
    async def overview_capture(request: Request) -> dict[str, Any]:
        """CLIENT-side OVERVIEW timelapse frame: the browser grabs a frame off the ASSIGNED overview
        camera on a timer during a recorded print and POSTs the encoded image as the raw body.
        Stored
        time-ordered under ``<run>/overview/`` for a whole-print overview timelapse. 409 when no run
        is recording (frames only make sense inside a run)."""
        run_dir = rec().current_run_dir
        if run_dir is None:
            raise HTTPException(409, "no active recording run to store the overview frame under")
        body = await request.body()
        if not body:
            raise HTTPException(400, "empty image body")
        import cv2

        arr = cv2.imdecode(np.frombuffer(body, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise HTTPException(400, "could not decode uploaded image")
        write_overview_frame(run_dir, arr)
        return {"stored": True}

    def _with_calibration_trust(out: dict[str, Any]) -> dict[str, Any]:
        """Advisory: flag when the active calibration has no PASSING scale validation, so a
        never read as trustworthy on an unvalidated calibration. Never overrides an existing warning
        and never changes status."""
        calib = load_calibration(vision_calibration_path)
        if calib is not None and not out.get("calibration_warning"):
            warn = calibration_validation_warning(
                calib.version, load_validation(root / ".vision_validation.json")
            )
            if warn:
                out["calibration_warning"] = warn
        return out

    @app.post("/api/analysis/{run}/dimensional")
    def analysis_dimensional_run(
        run: str, body: DimensionalAnalyzeRequest | None = None
    ) -> dict[str, Any]:
        """Run (or re-run) Lane A dimensional analysis on a recorded run and persist it.

        Returns the report dict. Non-ok statuses (no_capture / no_calibration / roi_failed)
        are honest 200 reports, not HTTP errors; only a bad run name (400) or unknown run
        (404) are errors, via the shared run-path validation.
        """
        run_dir = _run_dir_404(run)
        req = body or DimensionalAnalyzeRequest()
        nominals = {**DEFAULTS, **req.nominals} if req.nominals else DEFAULTS
        report = analyze_run(
            run_dir,
            layer=req.layer,
            stage=req.stage,
            rois=req.rois,
            circle=req.circle.model_dump() if req.circle else None,
            nominals=nominals,
        )
        return _with_calibration_trust(report.to_dict())

    @app.get("/api/analysis/{run}/dimensional")
    def analysis_dimensional_get(run: str) -> dict[str, Any]:
        """Return a run's persisted dimensional report, or {status: "not_run"} if absent."""
        run_dir = _run_dir_404(run)
        report = load_report(run_dir)
        if report is None:
            return {"status": "not_run", "run": run}
        return _with_calibration_trust(report)

    @app.get("/api/analysis/{run}/lane-b")
    def analysis_lane_b(
        run: str, layer: int, folder: str, stage: str = "post_jet"
    ) -> dict[str, Any]:
        """Lane B — CAD-vs-real deviation heatmap for one layer. Compares the run's registered
        science capture of `layer` against that layer in job `folder`'s CAD slice. Non-ok statuses
        (no_capture / no_calibration / no_contour) are honest 200 reports; a bad run (400/404) or
        unknown job folder (404) are errors. NOTE: the two outlines are centroid-aligned, so this
        reports shape+size deviation independent of bed placement; registration scale still wants
        validation on real captures."""
        run_dir = _run_dir_404(run)
        cap = _select_capture(read_manifest(run_dir), layer, stage)
        if cap is None:
            return {"status": "no_capture", "run": run, "layer": layer, "stage": stage}
        registered_rel = str(cap["registered"])
        mm_per_px = _read_mm_per_px(_sidecar_path_for(run_dir, registered_rel))
        if mm_per_px is None:
            return {"status": "no_calibration", "message": "capture has no registered mm_per_px"}
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None:
            raise HTTPException(404, f"no job folder {folder!r}")
        try:
            cad_png, cad_mm_per_px = layer_png_scaled(job, layer)
        except IndexError as exc:
            raise HTTPException(404, str(exc)) from exc
        cap_path = (run_dir / registered_rel).resolve()
        if cap_path.parent != run_dir.resolve() and run_dir.resolve() not in cap_path.parents:
            raise HTTPException(400, "capture path escapes the run directory")
        report = analyze_lane_b_from_pngs(
            cap_path.read_bytes(), cad_png, mm_per_px, cad_mm_per_px
        )
        return {
            "run": run, "layer": layer, "folder": folder,
            "capture_url": _vision_file_url(run, registered_rel),  # to overlay the heatmap on
            **report,
        }

    # ---- diff map: what changed between two bed photos ---------------------------------------
    _diff_cache: dict[tuple[str, str, str | None, float], dict[str, Any]] = {}

    def _run_photo(run_dir: Path, rec: dict[str, Any] | None) -> np.ndarray | None:
        if rec is None or not rec.get("registered"):
            return None
        p = (run_dir / str(rec["registered"])).resolve()
        if run_dir.resolve() not in p.parents or not p.is_file():
            return None
        return cv2.imdecode(np.frombuffer(p.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)

    def _photo_record(records: list[dict[str, Any]], layer: int, stage: str
                      ) -> dict[str, Any] | None:
        return next((r for r in records if int(r.get("layer", -1)) == layer
                     and r.get("stage") == stage and r.get("registered")), None)

    @app.get("/api/analysis/{run}/diff.png")
    def analysis_diff_png(run: str, layer: int, stage: str = "post_jet",
                          ref_stage: str | None = None, ref_layer: int | None = None,
                          gain: float = Query(4.0, ge=0.5, le=32.0),
                          max_w: int = Query(1280, ge=160, le=1920)) -> Response:
        """The amplified difference (layer, stage) minus (ref_layer, ref_stage): mid-grey where
        nothing changed. Default reference: the same layer's ref_stage if given, else the same
        stage on the previous layer. Works on raw (uncalibrated) photos."""
        run_dir = _run_dir_404(run)
        records = read_manifest(run_dir)
        rl = ref_layer if ref_layer is not None else (layer if ref_stage else layer - 1)
        after = _run_photo(run_dir, _photo_record(records, layer, stage))
        before = _run_photo(run_dir, _photo_record(records, rl, ref_stage or stage))
        if after is None or before is None:
            raise HTTPException(404, f"no {stage} photo for layer {layer} or no reference photo "
                                     f"({ref_stage or stage}, layer {rl})")
        img = diff_image(before, after, gain=gain, max_w=max_w)
        return Response(encode_png(img), media_type="image/png",
                        headers={"cache-control": "max-age=3600"})

    @app.get("/api/analysis/{run}/diff-scores")
    def analysis_diff_scores(run: str, stage: str = "post_jet",
                             ref_stage: str | None = None) -> dict[str, Any]:
        """Per layer, how much changed: stage vs ref_stage of the same layer, or (no ref_stage)
        vs the same stage on the previous layer. Lists the run's stages for the pickers."""
        run_dir = _run_dir_404(run)
        records = read_manifest(run_dir)
        stages = sorted({str(r.get("stage")) for r in records if r.get("registered")})
        mpath = run_dir / "vision" / "manifest.json"
        key = (str(run_dir), stage, ref_stage, mpath.stat().st_mtime if mpath.exists() else 0.0)
        if key not in _diff_cache:
            rows = score_rows(records, stage, ref_stage, lambda r: _run_photo(run_dir, r))
            _diff_cache[key] = {"run": run, "stage": stage, "ref_stage": ref_stage,
                                "stages": stages, "layers": rows}
            while len(_diff_cache) > 32:
                _diff_cache.pop(next(iter(_diff_cache)))
        return _diff_cache[key]

    # ---- print check: where binder landed vs the slice --------------------------------------
    def _capture_exact(records: list[dict[str, Any]], layer: int, stage: str
                       ) -> dict[str, Any] | None:
        return next((r for r in records if int(r.get("layer", -1)) == layer
                     and r.get("stage") == stage and r.get("registered")), None)

    def _read_registered(run_dir: Path, rel: str) -> np.ndarray:
        p = (run_dir / rel).resolve()
        if run_dir.resolve() not in p.parents:
            raise HTTPException(400, "capture path escapes the run directory")
        img = cv2.imdecode(np.frombuffer(p.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise HTTPException(422, f"could not read {rel}")
        return img

    def _print_check(run: str, layer: int, folder: str, keep_arrays: bool = False
                     ) -> dict[str, Any]:
        run_dir = _run_dir_404(run)
        records = read_manifest(run_dir)
        post = _capture_exact(records, layer, "post_jet")
        if post is None:
            return {"status": "no_capture", "run": run, "layer": layer,
                    "message": "no post_jet photo for this layer"}
        mm_per_px = _read_mm_per_px(_sidecar_path_for(run_dir, str(post["registered"])))
        if mm_per_px is None:
            return {"status": "no_calibration", "run": run, "layer": layer,
                    "message": "the photo isn't registered to the bed (no bed calibration)"}
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None:
            raise HTTPException(404, f"no job folder {folder!r}")
        cad = int(post.get("cad_layer") or layer)
        try:
            page_png, page_mm = layer_png_scaled(job, cad, max_px=2400)
        except IndexError as exc:
            raise HTTPException(404, str(exc)) from exc
        page = cv2.imdecode(np.frombuffer(page_png, np.uint8), cv2.IMREAD_GRAYSCALE)
        if page is None:
            raise HTTPException(422, f"could not read layer {cad} of {folder}")
        pre_rec = _capture_exact(records, layer, "pre_jet")
        pre = _read_registered(run_dir, str(pre_rec["registered"])) if pre_rec else None
        sw_path = run_dir / "meteor" / f"swaths_cad_{cad:04d}.json"
        swaths = None
        if sw_path.is_file():
            try:
                swaths = json.loads(sw_path.read_text()).get("swaths") or None
            except (OSError, ValueError):
                swaths = None
        res = check_layer(_read_registered(run_dir, str(post["registered"])), page,
                          photo_mm_per_px=mm_per_px, page_mm_per_px=page_mm, pre=pre,
                          swaths=swaths, dpi=float(job.dpi or 720), keep_arrays=keep_arrays)
        return {"run": run, "layer": layer, "cad_layer": cad, "folder": folder,
                "has_swaths": swaths is not None, **res}

    @app.get("/api/analysis/{run}/nozzle-check")
    def analysis_nozzle_check(run: str, folder: str, layer: int | None = None) -> dict[str, Any]:
        """A printed nozzle-check ladder (job `folder`): which nozzles left no dash. Uses the run's
        registered post_jet (and pre_jet) photo of `layer`, or the first one with a photo."""
        run_dir = _run_dir_404(run)
        job = next((j for j in jobs.scan() if j.dir.name == folder), None)
        if job is None or not (job.dir / "nozzle_ladder.json").is_file():
            raise HTTPException(404, f"{folder!r} is not a nozzle-check job")
        layout = json.loads((job.dir / "nozzle_ladder.json").read_text())
        records = read_manifest(run_dir)
        if layer is None:
            layer = min((int(r["layer"]) for r in records
                         if r.get("stage") == "post_jet" and r.get("registered")), default=-1)
        post = _capture_exact(records, layer, "post_jet")
        if post is None:
            return {"status": "no_capture", "message": "no post_jet photo in this run"}
        mm_per_px = _read_mm_per_px(_sidecar_path_for(run_dir, str(post["registered"])))
        if mm_per_px is None:
            return {"status": "no_calibration",
                    "message": "the photo isn't registered to the bed (no bed calibration)"}
        pre_rec = _capture_exact(records, layer, "pre_jet")
        pre = _read_registered(run_dir, str(pre_rec["registered"])) if pre_rec else None
        res = analyze_ladder(_read_registered(run_dir, str(post["registered"])), layout,
                             photo_mm_per_px=mm_per_px, pre=pre)
        return {"run": run, "folder": folder, "layer": layer, **res}

    def _meteor_head_config() -> dict[str, Any] | None:
        """Meteor's head setup (waveform, palette, voltages) as saved in its cfg, for the run's
        metadata. Read from this machine's cfg only when Meteor runs here or one is named; None
        when there's no cfg to read. Never blocks a print."""
        p = getattr(app.state, "meteor_cfg_path", None)
        if p is None and (meteor_cfg or getattr(app.state, "meteor_cfg_local", False)):
            p = resolve_cfg_path(meteor_cfg)
        if p is None:
            return None
        try:
            return MeteorCfg.load(Path(p)).run_snapshot()
        except (OSError, ValueError) as e:
            log.warning("couldn't read the Meteor cfg for the run record: %s", e)
            return None

    def _encoder_cfg() -> tuple[int, int] | None:
        p = getattr(app.state, "meteor_cfg_path", None)
        if p is None:
            return None
        try:
            cfg = MeteorCfg.load(Path(p))
            m, d = cfg.get("Encoder", "Multiplier"), cfg.get("Encoder", "Divider")
            if not m or not d:
                return None
            mi, di = int(str(m)), int(str(d))
            return (mi, di) if mi > 0 and di > 0 else None
        except (OSError, ValueError):
            return None

    def _encoder_report(run: str) -> dict[str, Any]:
        run_dir = _run_dir_404(run)
        enc = encoder_from_rows(read_csv_rows(run_dir / "meteor" / "encoder.csv"))
        gan = gantry_from_rows(read_csv_rows(run_dir / "telemetry.csv"))
        res = compare_encoder(enc, gan, encoder_cfg=_encoder_cfg())
        res["run"] = run
        res["calibration"] = encoder_cal.load(root / ".calibrations")
        return res

    @app.get("/api/analysis/{run}/encoder")
    def analysis_encoder(run: str) -> dict[str, Any]:
        """Meteor's encoder against the printhead gantry over a run: the scale, offset and time lag
        between them, what's left over (by position and by pass), speeds and accelerations, and
        Meteor's fire frequency against the encoder. Reads the run's files only."""
        return _encoder_report(run)

    @app.get("/api/meteor/encoder")
    def meteor_encoder_live() -> dict[str, Any]:
        """The encoder now: position, speed, acceleration, fire frequency, the gantry beside it and
        the drift between them over the last minute of motion."""
        sampler = getattr(app.state, "encoder_sampler", None)
        if sampler is None:
            return {"state": "off", "error": "Meteor isn't enabled on this operator"}
        live: dict[str, Any] = sampler.live()
        return live

    @app.get("/api/encoder/calibration")
    def encoder_calibration_get() -> dict[str, Any]:
        folder = root / ".calibrations"
        return {"calibration": encoder_cal.load(folder), "history": encoder_cal.history(folder),
                "nominal_mm_per_px": NOMINAL_MM_PER_PX}

    @app.post("/api/encoder/calibration")
    def encoder_calibration_save(body: EncoderCalibrationBody) -> dict[str, Any]:
        """Save the encoder-to-gantry calibration from a run's fit, or from the live fit with no
        saved scale applied. VPI's record only: Meteor's cfg and MachineMotion are not touched."""
        if body.source == "run":
            if not body.run:
                raise HTTPException(400, "run is required")
            res = _encoder_report(body.run)
            source = f"run {body.run}"
        elif body.source == "sweep":
            sweep = getattr(app.state, "encoder_sweep", None)
            snap = sweep.snapshot() if sweep is not None else None
            if snap is None or snap["state"] != "done" or not snap["result"]:
                raise HTTPException(409, "no finished calibration sweep to use")
            res = snap["result"]
            source = f"sweep {snap['saved'] or ''}".strip()
        else:
            sampler = getattr(app.state, "encoder_sampler", None)
            if sampler is None:
                raise HTTPException(409, "Meteor isn't enabled on this operator")
            enc, gan = sampler.series()  # everything buffered (the last few minutes)
            res = compare_encoder(enc, gan, encoder_cfg=_encoder_cfg())
            source = "live"
        if res.get("status") != "ok":
            raise HTTPException(409, f"nothing to calibrate from ({res.get('status')})")
        try:
            record = encoder_cal.calibration_from_summary(res["summary"], source=source)
        except encoder_cal.EncoderCalibrationError as exc:
            raise HTTPException(409, str(exc)) from exc
        encoder_cal.save(root / ".calibrations", record)
        ev("encoder_calibration_save", {k: record[k] for k in
                                         ("mm_per_px", "scale_ppm", "lag_ms", "source")})
        return {"calibration": record}

    def _sweep_busy() -> list[str]:
        busy: list[str] = []
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            busy.append("a print is running")
        bl = backlash_routine()
        if bl is not None and bl.snapshot()["state"] == "running":
            busy.append("a backlash calibration is running")
        sw = getattr(app.state, "encoder_sweep", None)
        if sw is not None and sw.running:
            busy.append("a sweep is already running")
        return busy

    def _sweep_plan(body: EncoderSweepBody) -> SweepPlan:
        plan = app.state.print_settings
        lim = ctrl().limits
        a = float(body.from_mm) if body.from_mm is not None else plan.printhead_home_mm + 20.0
        b = float(body.to_mm) if body.to_mm is not None else plan.printhead_end_mm - 20.0
        for v in (a, b):
            if abs(lim.clamp_position(SWEEP_PRINTHEAD, v) - v) > 1e-6:
                raise HTTPException(400, f"{v:g} mm is outside the printhead gantry's limits")
        if abs(b - a) < SWEEP_MIN_SPAN_MM:
            raise HTTPException(
                400, f"sweep at least {SWEEP_MIN_SPAN_MM:g} mm (asked {abs(b - a):g})")
        raw = body.speeds or [plan.printing.printhead_speed, plan.printing.printhead_speed / 2]
        speeds = []
        for v in raw:
            if v <= 0:
                raise HTTPException(400, "speeds must be positive")
            c = lim.clamp_speed(SWEEP_PRINTHEAD, float(v))
            if abs(c - v) > 1e-6:
                raise HTTPException(400, f"{v:g} mm/s is over the printhead gantry's limit ({c:g})")
            speeds.append(c)
        return SweepPlan(from_mm=a, to_mm=b, speeds=tuple(speeds), reps=body.reps, stops=body.stops,
                         dwell_s=body.dwell_s, accel=plan.printing.printhead_accel,
                         restore_speed=plan.printing.printhead_speed,
                         restore_accel=plan.printing.printhead_accel)

    def _sweep_problems() -> list[str]:
        sampler = getattr(app.state, "encoder_sampler", None)
        return sweep_preflight(
            ctrl().snapshot(), dock_mm=app.state.print_settings.recoater_home_mm,
            sampler_state=sampler.state if sampler is not None else None, busy=_sweep_busy())

    @app.get("/api/encoder/sweep")
    def encoder_sweep_status() -> dict[str, Any]:
        """The calibration sweep: what it would do (defaults), whether it may start now and why
        not, and the current or last sweep's progress and result."""
        sw = getattr(app.state, "encoder_sweep", None)
        try:
            defaults = dataclasses.asdict(_sweep_plan(EncoderSweepBody()))
        except HTTPException as exc:
            defaults = {"error": exc.detail}
        snap = ctrl().snapshot()
        pos = ((snap.get("telemetry") or {}).get("positions") or {}).get(str(SWEEP_PRINTHEAD))
        if "error" not in defaults:
            plan = _sweep_plan(EncoderSweepBody())
            defaults["est_s"] = sweep_estimate_s(plan, None if pos is None else float(pos))
        out = sw.snapshot() if sw is not None else None
        if out is not None and out.get("result"):
            out["result"] = {**out["result"], "run": None,
                             "calibration": encoder_cal.load(root / ".calibrations")}
        return {"problems": _sweep_problems(), "dock_mm": app.state.print_settings.recoater_home_mm,
                "dock_tol_mm": SWEEP_DOCK_TOL_MM, "defaults": defaults, "sweep": out}

    @app.post("/api/encoder/sweep")
    def encoder_sweep_start(body: EncoderSweepBody) -> dict[str, Any]:
        """Start the calibration sweep: moves the printhead gantry (axis 3) only, with the recoater
        docked at home for the whole sweep."""
        problems = _sweep_problems()
        if problems:
            raise HTTPException(409, "cannot sweep: " + "; ".join(problems))
        plan = _sweep_plan(body)
        sampler = app.state.encoder_sampler
        cal_dir = root / ".calibrations" / "encoder_sweeps"

        def analyze(data: Any) -> dict[str, Any]:
            enc, gan = data
            return compare_encoder(enc, gan, encoder_cfg=_encoder_cfg())

        def save(data: Any, result: dict[str, Any]) -> str | None:
            enc, gan = data
            name = time.strftime("%Y%m%d_%H%M%S")
            d = cal_dir / name
            d.mkdir(parents=True, exist_ok=True)
            with (d / "encoder.csv").open("w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["host_timestamp_ns", "x_px", "freq_hz", "pd_count"])
                for t, x, f, pd in zip(enc.t, enc.x, enc.freq, enc.pd, strict=True):
                    w.writerow([int(round(t * 1e9)), *("" if v != v else v for v in (x, f, pd))])
            with (d / "gantry.csv").open("w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["host_timestamp_ns", "pos_3", "vspeed_3"])
                for t, p, sp in zip(gan.t, gan.pos, gan.speed, strict=True):
                    w.writerow([int(round(t * 1e9)), *("" if v != v else v for v in (p, sp))])
            (d / "report.json").write_text(json.dumps(
                {"plan": dataclasses.asdict(plan), "summary": result.get("summary"),
                 "status": result.get("status")}, indent=2, default=str))
            return name

        def finished(snap: dict[str, Any]) -> None:
            res = snap.get("result") or {}
            ev("encoder_sweep_end", {"state": snap["state"], "error": snap.get("error"),
                                     "saved": snap.get("saved"),
                                     "scale_ppm": (res.get("summary") or {}).get("scale_ppm")})

        c = ctrl()
        ops = SweepOps(
            move_abs=c.move_absolute, settle=ControllerMover(c).settle,
            set_speed=c.set_max_speed, set_accel=c.set_max_accel, snapshot=c.snapshot,
            set_fast_poll=c.set_fast_poll,
            fast_poll_after=lambda: rec().current_run_dir is not None,
        )
        sweep = EncoderSweep(ops, plan, dock_mm=app.state.print_settings.recoater_home_mm,
                             begin_capture=sampler.begin_capture, end_capture=sampler.end_capture,
                             analyze=analyze, on_done=save, on_finish=finished)
        app.state.encoder_sweep = sweep
        sweep.start_thread()
        ev("encoder_sweep_start", {"from_mm": plan.from_mm, "to_mm": plan.to_mm,
                                   "speeds": list(plan.speeds), "est_s": round(sweep.est_s)})
        return sweep.snapshot()

    @app.post("/api/encoder/sweep/cancel")
    def encoder_sweep_cancel() -> dict[str, Any]:
        sw = getattr(app.state, "encoder_sweep", None)
        if sw is None or not sw.running:
            raise HTTPException(409, "no sweep running")
        sw.cancel()
        ev("encoder_sweep_cancel", {})
        out: dict[str, Any] = sw.snapshot()
        return out

    @app.delete("/api/encoder/calibration")
    def encoder_calibration_clear() -> dict[str, Any]:
        encoder_cal.clear(root / ".calibrations")
        ev("encoder_calibration_clear", {})
        return {"calibration": None}

    @app.get("/api/analysis/{run}/print-check")
    def analysis_print_check(run: str, layer: int, folder: str) -> dict[str, Any]:
        """One printing layer: coverage of the part, overspray, per-swath coverage and
        streaks along the scan (dead nozzles), from the pre/post-jetting photos."""
        return _print_check(run, layer, folder)

    @app.get("/api/analysis/{run}/print-check.png")
    def analysis_print_check_png(run: str, layer: int, folder: str) -> Response:
        res = _print_check(run, layer, folder, keep_arrays=True)
        if res.get("status") != "ok":
            raise HTTPException(404, res.get("message", res.get("status")))
        return Response(overlay_png(res), media_type="image/png")

    @app.get("/api/analysis/{run}/print-check-summary")
    def analysis_print_check_summary(run: str, folder: str) -> dict[str, Any]:
        """Every layer with a post_jet photo: verdict, coverage, streak and low-swath counts."""
        run_dir = _run_dir_404(run)
        layers = sorted({int(r["layer"]) for r in read_manifest(run_dir)
                         if r.get("stage") == "post_jet" and r.get("registered")})
        rows = []
        for lyr in layers:
            r = _print_check(run, lyr, folder)
            rows.append({"layer": lyr, "cad_layer": r.get("cad_layer"),
                         "status": r.get("status"), "verdict": r.get("verdict"),
                         "coverage": r.get("coverage"), "overspray": r.get("overspray"),
                         "streaks": len(r.get("streaks") or []),
                         "low_swaths": sum(1 for s in r.get("swaths") or []
                                           if s.get("flag") == "low")})
        return {"run": run, "folder": folder, "layers": rows}

    @app.get("/api/vision/runs/{run}/file")
    def vision_run_file(run: str, path: str, thumb: bool = False) -> Response:
        """Serve one file from a run's vision/ subtree (registered capture image or sidecar
        JSON). Security-critical: `path` is attacker-controlled query input, so the resolved
        real path is checked to still be inside this run's vision/ directory before anything
        is read from disk — this rejects `..` escapes, absolute-path overrides, and symlink
        escapes alike (Path.resolve() follows symlinks to their real target)."""
        run_root = _run_dir_404(run)  # local or a mounted drive
        vision_root = run_root / "vision"
        try:
            vision_root_resolved = vision_root.resolve()
        except OSError as exc:
            raise HTTPException(404, "not found") from exc
        try:
            resolved = (run_root / path).resolve()
        except OSError as exc:
            raise HTTPException(404, "not found") from exc
        if not resolved.is_relative_to(vision_root_resolved):
            raise HTTPException(403, "path escapes the run's vision directory")
        if resolved.suffix.lower() not in VISION_FILE_MEDIA_TYPES:
            raise HTTPException(403, "unsupported file type")
        if not resolved.is_file():
            raise HTTPException(404, "not found")
        if thumb and resolved.suffix.lower() in (".webp", ".png", ".jpg", ".jpeg"):
            return Response(_still_thumbnail(resolved, vision_root_resolved),
                            media_type="image/jpeg")
        return FileResponse(resolved, media_type=VISION_FILE_MEDIA_TYPES[resolved.suffix.lower()])

    def _still_thumbnail(still: Path, vision_root: Path, width: int = 480) -> bytes:
        """A <=``width`` px JPEG of a science still for the Runs grid (the full-res lossless
        still froze the lab PC's browser, 2026-12-17). Made once, cached under vision/.thumbs/;
        a read-only run (offload drive) just isn't cached."""
        cached = vision_root / ".thumbs" / still.relative_to(vision_root).with_suffix(".jpg")
        if cached.is_file() and cached.stat().st_mtime >= still.stat().st_mtime:
            return cached.read_bytes()
        from PIL import Image  # noqa: PLC0415 - only the Runs grid needs it

        with Image.open(still) as im:
            im.draft("RGB", (width, width))
            small = im.convert("RGB")
            small.thumbnail((width, width * 4))
            buf = io.BytesIO()
            small.save(buf, "JPEG", quality=80)
        data = buf.getvalue()
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(data)
        except OSError as exc:
            log.info("thumbnail not cached (%s): %s", cached, exc)
        return data

    @app.get("/api/vision/science/frame.jpg")
    def vision_science_frame() -> Response:
        """One still from the SCIENCE camera as a JPEG, on demand (open -> grab -> close). Used by
        the capture-pose calibration overlay to aim the overhead cam over the bed. 503 when no
        science camera is available."""
        vision = vision_service()
        if vision is None:
            raise HTTPException(503, "no science camera available")
        try:
            frame = vision.grab_once()
        except Exception as exc:  # noqa: BLE001 - a grab failure -> 502, never a 500
            raise HTTPException(502, f"frame grab failed: {exc}") from exc
        return Response(content=encode_jpeg(frame.image), media_type="image/jpeg")

    @app.get("/api/vision/science/stream")
    def vision_science_stream() -> StreamingResponse:
        """Live MJPEG from the SCIENCE camera for the capture-pose alignment overlay. Setup-only: it
        holds the science source open, so it is refused (409) while a print/routine runs (that owns
        the capture source). 503 when no science camera is available."""
        if printer().state in (PrintState.RUNNING, PrintState.PAUSED):
            raise HTTPException(409, "a print is running; the science stream is for setup only")
        vision = vision_service()
        if vision is None:
            raise HTTPException(503, "no science camera available")
        stream = vision.stream_jpeg()
        try:
            first = next(stream)  # eager open so a broken camera -> 503, not a half-open 200
        except StopIteration as exc:
            raise HTTPException(503, "science camera produced no frame") from exc
        except Exception as exc:  # noqa: BLE001 - a failed open -> 503, not a 500
            stream.close()
            raise HTTPException(503, f"science camera unavailable: {exc}") from exc

        def gen() -> Iterator[bytes]:
            try:
                yield first
                yield from stream
            finally:
                stream.close()  # closes the source + releases the lock on client disconnect

        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/api/vision/overview/stream")
    def vision_overview_stream() -> StreamingResponse:
        # The dedicated OVERVIEW camera only — never the science source, which the vision
        # worker owns and is not safe to share (I1). Absent/broken overview camera -> 503.
        # Camera-on-demand: frames() is the on-demand trigger — it opens the device for THIS
        # viewer (releasing it when the last viewer disconnects). It opens eagerly so a broken
        # camera surfaces here as a 503, not a half-open 200.
        streamer = overview_streamer()
        if streamer is None:
            raise HTTPException(503, "no dedicated overview camera available")
        try:
            stream = streamer.frames()
        except Exception as exc:  # noqa: BLE001 - a failed on-demand open -> 503, not a 500
            raise HTTPException(503, f"overview camera unavailable: {exc}") from exc
        return StreamingResponse(
            stream, media_type="multipart/x-mixed-replace; boundary=frame"
        )

    # ---- websocket --------------------------------------------------------------------------
    @app.websocket("/ws/telemetry")
    async def ws_telemetry(ws: WebSocket) -> None:
        await ws.accept()
        try:
            while True:
                await ws.send_json(status_payload())
                await asyncio.sleep(0.1)
        except WebSocketDisconnect:
            return

    def _autocal_saved(calib: Calibration) -> None:
        vision = vision_service()
        if vision is not None:
            vision.set_calibration(calib)

    # The last sweep's photos, LOCAL and outside Dropbox (Matt, 2026-10-21): ~500 MB per run
    # at 20 MP, overwritten by the next run; used to compare detection methods on real images.
    autocal_photos = autocal_photo_dir or Path(
        os.environ.get("VPI_AUTOCAL_PHOTO_DIR") or Path.home() / ".vpi-cache" / "autocal_last")
    register_autocal_routes(
        app,
        root=root,
        capture_pose=lambda: float(app.state.print_settings.capture_recoater_mm),
        calibration_path=vision_calibration_path,
        on_saved=_autocal_saved,
        events=ev,
        photo_dir=autocal_photos,
    )

    def _active_calibration() -> Calibration | None:
        vision = vision_service()
        if vision is not None and vision.calibration is not None:
            return vision.calibration
        return load_calibration(vision_calibration_path)

    register_calibration_history_routes(
        app, root=root, calibration_path=vision_calibration_path, active=_active_calibration,
        on_activated=_autocal_saved, events=ev,
    )

    def _backfill_history() -> None:
        """Archive a calibration saved before the history existed (once; ~2 s at 20 MP)."""
        try:
            calib = load_calibration(vision_calibration_path)
            if calib is None:
                return
            sweep_file = root / ".autocal_last_sweep.json"
            sweep = json.loads(sweep_file.read_text(encoding="utf-8")) \
                if sweep_file.is_file() else None
            if backfill_active(root, calib, sweep=sweep, photo_dir=autocal_photos):
                log.info("calibration history: archived %s", calib.version)
        except (OSError, ValueError, KeyError) as exc:
            log.warning("calibration history backfill skipped: %s", exc)

    threading.Thread(target=_backfill_history, name="calibration-history-backfill",
                     daemon=True).start()

    register_uvc_routes(
        app,
        (MacUvcBackend() if sys.platform == "darwin" else None)
        if uvc_backend == "auto" else uvc_backend,
        load_ignored_cameras,
        load_science_uid,
    )

    dist = frontend_dist or _DEFAULT_FRONTEND_DIST
    stale = stale_console_reason(dist)
    if stale is None:
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")
    else:
        # Never serve an old console silently (2026-10-21: localhost:8020 served 0.10.4 to a
        # 0.19.0 operator - the gitignored dist is not rebuilt by `git pull` + `uv sync`).
        log.info("not serving the local console: %s", stale)
        site_url = f"{site_origin.rstrip('/')}{SITE_CONSOLE_PATH}" if site_origin else None
        page = _console_pointer_page(stale, site_url)

        @app.get("/", include_in_schema=False)
        def local_console_pointer() -> HTMLResponse:
            return HTMLResponse(page, headers={"Cache-Control": "no-store"})
    # Outermost (added last): tunnel visitors need a session before anything else runs.
    app.add_middleware(RemoteGate, cfg_fn=lambda: remote.cfg)
    return app


__all__ = ["API_VERSION", "create_app", "install_cross_origin_policy"]
