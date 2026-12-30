"""VisionService: non-blocking EventLog sink + worker thread.

`on_event` runs synchronously on the caller's (control) thread and must NEVER block:
it only classifies the label and enqueues a `CaptureRequest`, dropping the oldest queued
request when full. All camera I/O (grab, register, write) happens on a background worker
thread, off the control path entirely.

Camera-on-demand (the "camera light stays on" fix): the science `FrameSource` is opened
only AROUND a capture (open -> grab_fresh -> close) on the worker thread and is never held
open while idle -- `start()` launches the worker but opens no device. `grab_once()` applies
the same open->grab->close discipline for the interactive calibration/validation grabs.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import numpy as np

from vention_printer_interface.vision.events import CaptureRequest, label_to_stage
from vention_printer_interface.vision.flat_field import (
    FlatField,
    apply_flat_field,
    load_flat_field,
)
from vention_printer_interface.vision.frame_integrity import frame_truncation
from vention_printer_interface.vision.frame_source import Frame, FrameSource
from vention_printer_interface.vision.registration import (
    Calibration,
    calibration_size_mismatch,
    register_frame,
)
from vention_printer_interface.vision.store import append_manifest, write_capture

log = logging.getLogger(__name__)


def image_has_usable_content(image: Any) -> bool:
    """Return False for empty UVC frames that still have valid dimensions/timestamps.

    The failed ELP/AVFoundation path observed in production returned black or nearly uniform gray
    20 MP rasters instead of raising. Sample down to at most 64x64 so this guard is cheap even for
    full-resolution stills. Thresholds are deliberately conservative: failed captures measured
    below 6.3 gray-level standard deviation, while real bed images measured above 47.
    """
    try:
        arr = np.asarray(image)
        if arr.ndim not in (2, 3) or arr.size == 0 or arr.shape[0] <= 0 or arr.shape[1] <= 0:
            return False
        row_step = max(1, arr.shape[0] // 64)
        col_step = max(1, arr.shape[1] // 64)
        sample = arr[::row_step, ::col_step]
        if sample.ndim == 3:
            sample = sample[..., :3].astype(np.float32).mean(axis=2)
        else:
            sample = sample.astype(np.float32)
        if not np.isfinite(sample).all():
            return False
        return bool(np.ptp(sample) >= 20.0 and np.std(sample) >= 8.0)
    except (TypeError, ValueError):
        return False


class VisionService:
    def __init__(
        self,
        source: FrameSource,
        run_dir_provider: Callable[[], Path | None],
        calibration: Calibration | None = None,
        camera_role: str | None = None,
        queue_max: int = 16,
        flat_field_path: Path | None = None,  # read per capture: a new one applies at once
    ) -> None:
        self._source = source
        self._run_dir_provider = run_dir_provider
        self._calibration = calibration
        self._camera_role = camera_role
        self._flat_field_path = flat_field_path
        self._q: queue.Queue[CaptureRequest] = queue.Queue(maxsize=queue_max)
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        # Serializes device use (worker captures vs. interactive grab_once) and tracks whether
        # the source is currently open so the explicit release in stop() never double-closes.
        self._source_lock = threading.Lock()
        self._source_open = False
        self.drops = 0
        # Called after every capture attempt (layer, stage, stored?) so the print can stop holding
        # at the capture pose (control/capture_gate.py). Must not raise.
        self.on_settled: Callable[[int, str, bool], None] | None = None

    # ---- the EventLog sink: enqueue and return, nothing else -----------------------------
    def on_event(self, label: str, data: dict[str, Any]) -> None:
        stage = label_to_stage(label)
        if stage is None:
            return
        pl = data.get("print_layer")
        req = CaptureRequest(
            layer=int(data.get("layer", 0)),
            stage=stage,
            host_timestamp_ns=int(data.get("host_timestamp_ns", 0)),
            axis_positions_mm=dict(data.get("axis_positions_mm", {})),
            job=dict(data.get("job", {})),
            print_layer=int(pl) if isinstance(pl, int | float) else None,
        )
        try:
            self._q.put_nowait(req)
        except queue.Full:
            try:  # drop oldest, enqueue newest
                self._q.get_nowait()
                self.drops += 1
                self._q.put_nowait(req)
            except queue.Empty:
                self.drops += 1

    @property
    def calibration(self) -> Calibration | None:
        return self._calibration

    def set_calibration(self, calibration: Calibration | None) -> None:
        """Hot-swap the calibration used by future captures (control-thread accessor)."""
        self._calibration = calibration

    def start(self) -> None:
        # On-demand: launch the worker but do NOT open the device -- the camera stays off
        # until a capture actually needs it.
        self._stop.clear()
        self._worker = threading.Thread(target=self._run, name="vision-worker", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=3.0)
            self._worker = None
        # Explicit release: close the device if a capture (or a crash) left it open.
        with self._source_lock:
            self._close_source_locked()

    def grab_once(self) -> Frame:
        """Open the device, grab one fresh frame, and close it -- for the interactive
        calibration/validation flows. Serialized with the worker via the source lock so the
        device is never opened twice; never leaves it open."""
        with self._source_lock:
            self._open_source_locked()
            try:
                return self._source.grab_fresh()
            finally:
                self._close_source_locked()

    def stream_jpeg(self, target_fps: float = 10.0) -> Generator[bytes, None, None]:
        """Live MJPEG frames from the science source for interactive alignment (the capture-pose
        calibration overlay). Holds the source open under the source lock and yields
        boundary-framed JPEG chunks until the client disconnects (the generator is closed). Because
        it holds the source lock, NO capture runs while a viewer streams — a setup/calibration
        tool; the route refuses it while a print is running."""
        from vention_printer_interface.vision.overview import encode_jpeg, mjpeg_chunk

        interval = 1.0 / target_fps if target_fps > 0 else 0.0
        with self._source_lock:
            self._open_source_locked()
            try:
                while True:
                    frame = self._source.grab_fresh()
                    yield mjpeg_chunk(encode_jpeg(frame.image))
                    if interval:
                        time.sleep(interval)
            finally:
                self._close_source_locked()

    def _open_source_locked(self) -> None:
        self._source.open()
        self._source_open = True

    def _close_source_locked(self) -> None:
        if not self._source_open:
            return
        try:
            self._source.close()
        except Exception as exc:  # noqa: BLE001 - a close failure must not crash the worker
            log.warning("vision source close failed: %s", exc)
        finally:
            self._source_open = False

    def drain(self, timeout: float = 2.0) -> None:
        """Test/util: block until the queue is empty and the worker is idle."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self._q.empty() and self._idle.is_set():
                return
            time.sleep(0.01)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                req = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            self._idle.clear()
            stored = False
            try:
                self._process(req)
                stored = True
            except Exception as exc:  # noqa: BLE001 - a capture failure must never crash the worker
                log.warning("vision capture failed (layer %s %s): %s", req.layer, req.stage, exc)
            finally:
                hook = self.on_settled
                if hook is not None:
                    try:
                        hook(req.layer, req.stage, stored)
                    except Exception as exc:  # noqa: BLE001 - a hook must never crash the worker
                        log.warning("vision on_settled hook failed: %s", exc)
                self._idle.set()

    def store_uploaded(
        self,
        image: Any,
        *,
        layer: int,
        stage: str,
        cad_layer: int | None = None,
        axis_positions: dict[str, float] | None = None,
        job: dict[str, Any] | None = None,
        host_timestamp_ns: int = 0,
    ) -> dict[str, str] | None:
        """Store a browser still using the same camera-independent writer as the API."""
        return store_uploaded(
            image, run_dir=self._run_dir_provider(), calibration=self._calibration,
            camera_role=self._camera_role, layer=layer, stage=stage, cad_layer=cad_layer,
            axis_positions=axis_positions, job=job, host_timestamp_ns=host_timestamp_ns,
        )

    def _process(self, req: CaptureRequest) -> None:
        base = self._run_dir_provider()
        if base is None:
            log.debug("no active run dir; dropping capture layer %s %s", req.layer, req.stage)
            return

        # Camera-on-demand: open the device only for this capture and close it immediately
        # after, so it is never held open while the worker sits idle between captures.
        with self._source_lock:
            self._open_source_locked()
            try:
                frame = self._source.grab_fresh()
                frame, stale = self._ensure_fresh(frame, req)
            finally:
                self._close_source_locked()
        if not image_has_usable_content(frame.image):
            raise ValueError("camera returned a blank or near-uniform frame")
        truncated = frame_truncation(frame.image, order="bgr")  # cv2 frames are BGR
        if truncated:
            raise ValueError(f"camera returned a {truncated}")
        even, flat_meta = _even_lighting(frame.image, load_flat_field(self._flat_field_path))
        registered, registered_space = register_frame(even, self._calibration)

        meta: dict[str, Any] = {
            "run_id": Path(base).name,
            "host_timestamp_ns": req.host_timestamp_ns or frame.timestamp_ns,
            "frame_timestamp_ns": frame.timestamp_ns,
            "stale": stale,
            "job": req.job,
            "axis_positions_mm": req.axis_positions_mm,
            "cad_layer": req.print_layer,  # printing/CAD layer index (excludes precoats)
            "camera": {
                "role": self._camera_role,
                "model": None,
                "asin": None,
                "device_id": None,
                "device_index": None,
            },
            "capture": {
                "requested": frame.settings.get("requested"),
                "actual": frame.settings.get("actual"),
            },
            "controls": {
                "exposure": frame.settings.get("exposure"),
                "gain": frame.settings.get("gain"),
                "white_balance": frame.settings.get("white_balance"),
                "auto_exposure": frame.settings.get("auto_exposure"),
                "auto_white_balance": frame.settings.get("auto_white_balance"),
            },
            "lens_notes": None,
            "calibration": _calibration_metadata(self._calibration, frame.image),
            "flat_field": flat_meta,
            "registered_space": registered_space,
        }

        paths = write_capture(
            Path(base),
            layer=req.layer,
            stage=req.stage,
            raw=frame.image,
            registered=registered,
            meta=meta,
        )

        registered_rel = Path(paths["registered"]).relative_to(Path(base)).as_posix()
        append_manifest(
            Path(base),
            {
                "run_id": meta["run_id"],
                "layer": req.layer,
                "cad_layer": req.print_layer,
                "stage": req.stage,
                "registered": registered_rel,
                "host_timestamp_ns": meta["host_timestamp_ns"],
            },
        )

    def _ensure_fresh(self, frame: Frame, req: CaptureRequest) -> tuple[Frame, bool]:
        """Capture-freshness guard: never hand a pre-event frame to the wrong stage.

        `grab_fresh()` already flushes the driver's buffer, but a frame can still
        predate the triggering event (e.g. a slow driver, a race on the discard
        count). When the event carries a `host_timestamp_ns`, re-grab once; if the
        second frame is still older than the event, accept it (never silently drop
        the capture) but log a warning so the staleness is recorded, not hidden.

        Returns `(frame, stale)` where `stale` is True only when the frame still
        predates the event after the re-grab — the sidecar records that flag so the
        staleness is durable, not merely a log line.
        """
        if not req.host_timestamp_ns:
            return frame, False
        if frame.timestamp_ns >= req.host_timestamp_ns:
            return frame, False
        frame = self._source.grab_fresh()
        if frame.timestamp_ns < req.host_timestamp_ns:
            log.warning(
                "vision capture stale: layer %s %s frame_timestamp_ns=%s predates "
                "host_timestamp_ns=%s after re-grab",
                req.layer,
                req.stage,
                frame.timestamp_ns,
                req.host_timestamp_ns,
            )
            return frame, True
        return frame, False


def _even_lighting(image: Any, ff: FlatField | None) -> tuple[Any, dict[str, Any] | None]:
    """The lighting-corrected still and its sidecar block (None = no correction saved)."""
    if ff is None:
        return image, None
    out, skipped = apply_flat_field(image, ff)
    return out, {"version": ff.version, "applied": skipped is None, "skipped_reason": skipped}


def _calibration_metadata(calibration: Calibration | None, image: Any) -> dict[str, Any] | None:
    """The sidecar's calibration block. ``applied`` says whether this still was actually measured
    with the calibration; when not, ``skipped_reason`` says why (a different image size)."""
    if calibration is None:
        return None
    skipped = calibration_size_mismatch(image, calibration)
    return {
        "version": calibration.version,
        "image_size": list(calibration.image_size) if calibration.image_size else None,
        "applied": skipped is None,
        "skipped_reason": skipped,
        "camera_matrix": None,
        "distortion_model": None,
        "distortion_coeffs": None,
        "bed_homography": calibration.H.tolist(),
        "validation": None,
    }


def store_uploaded(
    image: Any,
    *,
    run_dir: Path | None,
    calibration: Calibration | None = None,
    camera_role: str | None = "science",
    layer: int,
    stage: str,
    cad_layer: int | None = None,
    axis_positions: dict[str, float] | None = None,
    job: dict[str, Any] | None = None,
    host_timestamp_ns: int = 0,
    review: dict[str, Any] | None = None,
    flat_field: FlatField | None = None,
) -> dict[str, str] | None:
    """Store a CLIENT-uploaded still (the browser grabbed it from the assigned science camera
    and POSTed it here). Goes through the same register + write_capture + manifest path as a
    server grab, tagged source="client". Returns the written paths, or None if no run is active.
    This is the reliable capture path on macOS, where the server's cv2 device index mis-resolves
    between two identical cameras — the browser opens the right camera by its deviceId.
    ``review`` (still_check.review_still) adds the camera values, measured color and warnings."""
    base = run_dir
    if base is None:
        log.debug("no active run dir; dropping client capture layer %s %s", layer, stage)
        return None
    if not image_has_usable_content(image):
        raise ValueError("uploaded science image is blank or near-uniform")
    truncated = frame_truncation(image, order="bgr")  # decoded with cv2 -> BGR
    if truncated:
        raise ValueError(f"uploaded science image: {truncated}")
    even, flat_meta = _even_lighting(image, flat_field)
    registered, registered_space = register_frame(even, calibration)
    review = review or {}
    meta: dict[str, Any] = {
        "run_id": Path(base).name,
        "host_timestamp_ns": host_timestamp_ns or time.time_ns(),
        "job": job or {},
        "axis_positions_mm": axis_positions or {},
        "cad_layer": cad_layer,
        "camera": {"role": camera_role, "model": review.get("model"), "asin": None,
                   "device_id": review.get("device_id"), "device_index": None},
        "capture": {"requested": review.get("requested"),
                    "actual": {"width": int(image.shape[1]), "height": int(image.shape[0])}},
        "calibration": _calibration_metadata(calibration, image),
        "flat_field": flat_meta,
        "registered_space": registered_space,
        "source": "client",
        **{k: review[k] for k in ("controls", "lock", "color", "warnings") if k in review},
    }
    paths = write_capture(
        Path(base), layer=layer, stage=stage, raw=image, registered=registered, meta=meta
    )
    registered_rel = Path(paths["registered"]).relative_to(Path(base)).as_posix()
    append_manifest(
        Path(base),
        {
            "run_id": meta["run_id"],
            "layer": layer,
            "cad_layer": cad_layer,
            "stage": stage,
            "registered": registered_rel,
            "host_timestamp_ns": meta["host_timestamp_ns"],
        },
    )
    return paths
