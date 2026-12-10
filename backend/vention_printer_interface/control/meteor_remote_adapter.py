"""Meteor firing adapter backed by the Meteor Remote API (TCP/JSON to MetPrint).

Replaces the hot-folder adapter's "hope MetPrint advances one page per trigger" with an actual
handshake:

    arm(job)            AddPrintJobReq (pages 1..N of the sliced job) + OperateJobReq start
    spit / spit_if_due  SetSignalReq SIG_SPIT, position-interlocked (see meteor_remote.spit)
    fire_layer(n)       optionally SIG_FORCEPD (software product detect) while the carriage is
                        still parked: printing then starts ProductDetect.Xoffset ENCODER pixels
                        later, so TCP latency does not move the image
    confirm_layer(n)    PrintJobSingleStateReq(doc n-1) -> Printed, or raise: a missed trigger is
                        caught on the layer it happens instead of silently shifting every later page
    end_job()           stop + delete the job set from the preload image store

It satisfies the ``MeteorAdapter`` protocol in ``control/meteor.py`` so it can be swapped in for
``HotFolderMeteorAdapter`` without touching the choreography. Wiring new step kinds
(``meteor_spit`` / ``meteor_confirm``) into ``compile_print`` is a separate change (it also needs
the TypeScript mirror in frontend/src/lib/print_settings.ts).

UNVERIFIED ON HARDWARE (bench-test before a real build; see the design doc's Gate list):
- that a full path to ``<job>_Page1_Clr1.tif`` with firstpage/lastpage queues the whole page group
- that docId == page index - 1 for a single-copy multi-page job set
- that SIG_SPIT with waveform 0 is accepted while a job is started and waiting for a PD
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from ..jobs.store import JobInfo
from ..meteor_remote import DocState, MeteorClient, MeteorError, SpitRecord, SpitScheduler
from .meteor import MeteorStatus

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
_WINDOWS_ABS = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")  # C:\... or \\server\share


def parse_path_map(spec: str | None) -> tuple[str, str] | None:
    """``"SRC=DST"`` -> (SRC, DST): job paths under SRC on this machine are DST on the Meteor PC."""
    if not spec:
        return None
    src, sep, dst = spec.partition("=")
    if not sep or not src.strip() or not dst.strip():
        raise ValueError(f"meteor path map must be SRC=DST, got {spec!r}")
    return src.strip(), dst.strip()


def map_job_path(path: str, path_map: tuple[str, str] | None) -> str | None:
    """The path MetPrint should open for ``path``, or None when it can't be translated.

    With a map, a path under SRC becomes DST + the rest, joined with DST's separator (a Windows
    DST gets backslashes). Without one, the path is used as-is."""
    if path_map is None:
        return path
    src = path_map[0].replace("\\", "/").rstrip("/")
    norm = path.replace("\\", "/")
    if norm != src and not norm.startswith(src + "/"):
        return None
    rest = norm[len(src):].lstrip("/")
    win = bool(_WINDOWS_ABS.match(path_map[1]))
    sep = "\\" if win else "/"
    base = path_map[1].rstrip("/\\")
    return base + (sep + rest.replace("/", sep) if rest else "")


@dataclass
class LayerConfirm:
    layer: int
    state: str
    waited_s: float


# Meteor control queues one page per printing layer (print_settings forces n_jet_passes 1), so a
# job whose layers carry m > 1 jet-stroke pages would print page k as layer k. Refused until every
# stroke is queued.
_TWO_STROKE_REFUSAL = (
    "this job has {m} pages per layer (one per jet stroke); Meteor control prints one page per "
    "layer, so it would print the strokes as separate layers. Print it in MetPrint hot-folder "
    "mode with {m} jet passes"
)


@dataclass
class RemoteApiMeteorAdapter:
    client: MeteorClient
    trigger: str = "external"  # "external" (PD sensor / MM output) | "force_pd" (software PD)
    head: tuple[int, int, int] = (1, 1, 1)  # pcc, hdc, head for temperature checks
    temp_range_c: tuple[float, float] | None = None
    spitter: SpitScheduler | None = None
    confirm_timeout_s: float = 30.0
    name: str = "remote_api"
    jobid: str | None = None
    armed_job: str | None = None
    confirms: list[LayerConfirm] = field(default_factory=list)
    # Job paths on this machine -> the Meteor PC's, for an operator that isn't on the Meteor PC.
    path_map: tuple[str, str] | None = None

    # ---------------------------------------------------------------- readiness
    def status(self, job: JobInfo | None) -> MeteorStatus:
        try:
            self.client.query_api()
        except (MeteorError, OSError, TimeoutError) as e:
            return MeteorStatus(
                self.name,
                False,
                False,
                job.name if job else None,
                0,
                0,
                f"MetPrint Remote API unreachable at {self.client.host}: {e}",
            )
        if job is None:
            return MeteorStatus(
                self.name,
                True,
                False,
                None,
                0,
                0,
                "no job selected — select the sliced job Meteor will fire",
            )
        ready, expected = len(job.pages), job.layer_count
        if job.pages_per_layer > 1:
            return MeteorStatus(
                self.name,
                True,
                False,
                job.name,
                ready,
                expected,
                _TWO_STROKE_REFUSAL.format(m=job.pages_per_layer),
            )
        if not job.complete:
            return MeteorStatus(
                self.name,
                True,
                False,
                job.name,
                ready,
                expected,
                f"job incomplete — missing pages {job.missing_pages}",
            )
        if self.temp_range_c is not None:
            lo, hi = self.temp_range_c
            try:
                t = self.client.head_temperature(*self.head)
            except (MeteorError, TimeoutError) as e:
                return MeteorStatus(
                    self.name,
                    True,
                    False,
                    job.name,
                    ready,
                    expected,
                    f"head temperature unavailable: {e}",
                )
            if not lo <= t <= hi:
                return MeteorStatus(
                    self.name,
                    True,
                    False,
                    job.name,
                    ready,
                    expected,
                    f"head at {t:.1f} °C, outside {lo:.1f}–{hi:.1f} °C",
                )
        armed = " (armed)" if self.armed_job == job.name else ""
        return MeteorStatus(
            self.name,
            True,
            True,
            job.name,
            ready,
            expected,
            f"ready — {expected} layers, Remote API connected{armed}",
        )

    # ---------------------------------------------------------------- job control
    def arm(self, job: JobInfo, first_layer: int = 1) -> str:
        """Queue pages first_layer..N of ``job`` as one job set and start the queue."""
        if job.pages_per_layer > 1:
            raise MeteorError("arm", _TWO_STROKE_REFUSAL.format(m=job.pages_per_layer))
        if not job.complete:
            raise MeteorError("arm", f"job incomplete: missing {job.missing_pages}")
        jobid = f"{job.name}-{datetime.now():%Y%m%d-%H%M%S}"  # MetPrint keeps ids 100 days
        self.client.add_job(
            jobid,
            self.meteor_path(str(job.pages[first_layer - 1])),
            1,
            jobname=job.name,
            firstpage=first_layer,
            lastpage=job.layer_count,
        )
        self.client.start()
        self.jobid, self.armed_job = jobid, job.name
        self.confirms.clear()
        return jobid

    def meteor_path(self, path: str) -> str:
        """``path`` as the Meteor PC sees it. MetPrint opens the file itself, so a job on another
        machine needs its path translated (``--meteor-path-map``); refuse rather than queue a path
        MetPrint can't open."""
        mapped = map_job_path(path, self.path_map)
        if mapped is None:
            raise MeteorError(
                "arm", f"job path {path} is not under the meteor path map's source "
                f"{self.path_map[0] if self.path_map else ''}")
        remote = self.client.host.lower() not in LOCAL_HOSTS
        if remote and self.path_map is None and not _WINDOWS_ABS.match(mapped):
            raise MeteorError(
                "arm", f"Meteor runs on {self.client.host}, which can't open {path}. Start the "
                "operator with --meteor-path-map \"<this machine's Dropbox folder>=<the same "
                "folder on the Meteor PC>\" (or set VPI_METEOR_PATH_MAP).")
        return mapped

    def fire_layer(self, layer: int) -> None:
        if self.trigger == "force_pd":
            self.client.force_pd()
        if self.spitter is not None:
            self.spitter.note_layer()

    def confirm_layer(self, layer: int, timeout: float | None = None) -> LayerConfirm:
        """Block until page ``layer`` reports Printed; raise if it never starts (missed PD)."""
        if self.jobid is None:
            raise MeteorError("confirm_layer", "no job armed")
        t0 = time.monotonic()
        deadline = t0 + (timeout or self.confirm_timeout_s)
        state = ""
        while time.monotonic() < deadline:
            state = str(self.client.doc_state(self.jobid, layer - 1).get("docState", ""))
            if state == DocState.Printed:
                rec = LayerConfirm(layer, state, time.monotonic() - t0)
                self.confirms.append(rec)
                if self.spitter is not None:
                    self.spitter.note_fired()
                return rec
            if state in (DocState.JobIdNotFound, DocState.DocIdOutOfRange):
                break
            time.sleep(0.1)
        raise MeteorError("confirm_layer", f"layer {layer} not printed (last state {state!r})")

    def spit_if_due(self, layer: int | None = None) -> SpitRecord | None:
        return self.spitter.spit_if_due(layer) if self.spitter else None

    def end_job(self) -> None:
        if self.jobid is None:
            return
        try:
            self.client.stop()
        finally:
            try:
                self.client.delete_job(self.jobid)
            except MeteorError:
                pass  # already gone / FIFO mode
            self.jobid = self.armed_job = None

    # ---------------------------------------------------------------- telemetry
    def telemetry(self) -> dict[str, object]:
        out: dict[str, object] = {
            "jobid": self.jobid,
            "downlink": self.client.downlink_connected,
            "errors": list(self.client.errors)[-5:],
        }
        for key, fn in (
            ("head_temp_c", lambda: self.client.head_temperature(*self.head)),
            ("encoder", self.client.encoder),
        ):
            try:
                out[key] = fn()
            except (MeteorError, OSError, TimeoutError) as e:
                out[key] = f"unavailable: {e}"
        return out
