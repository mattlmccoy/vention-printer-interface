"""
Thread-safe Python client for the Meteor Remote API (MetPrint / MetIndustrial).

    from meteor_remote import MeteorClient
    with MeteorClient("192.168.1.50") as mc:          # or "localhost" on the controller PC
        mc.add_job("L0042", r"D:\\slices\\layer_0042_Clr1.tif")
        mc.start()
        mc.wait_job("L0042", timeout=120)
        mc.spit(200)                                   # all heads, 200 fires

Design notes
- One uplink socket, guarded by a lock: requests are strictly request/response,
  matched on 'sn'. MetPrint can take several seconds to Ack AddPrintJobReq
  (it writes the image to the PCC image store first), so per-call timeouts.
- Optional downlink listener thread: auto-Acks every event (MetPrint stops
  sending further events until the previous one is acknowledged), records
  job events, and calls user callbacks.
- No external dependencies (stdlib only) so it runs on any PC with Python 3.9+.
"""

from __future__ import annotations

import itertools
import json
import logging
import re
import socket
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .protocol import (
    DEFAULT_DOWNLINK_PORT,
    DEFAULT_UPLINK_PORT,
    DOWNLINK_ACKS,
    ENCODING,
    JobEvent,
    JobState,
    Operate,
    Result,
    Sig,
    signal_id,
)

log = logging.getLogger("meteor_remote")

Msg = dict[str, Any]  # one decoded MRA JSON message


# PrintEngine errors observed on the controller PC that are side effects of harmless reads, not
# faults: GetCalibrationReq on a Xaar 2002 logs this while filling the spare HeadVoltages entries
# (verified live 2026-12-08). Callers that latch faults on PrintEngineError should skip these.
BENIGN_ERROR_MARKERS = ("Invalid row in GetVDefault",)


def is_error_echo(text: str) -> bool:
    """MetIndustrial re-reports its own outgoing PrintEngineError log line as a new error."""
    return "METEOR<--REMOTE" in text and '"PrintEngineError"' in text


def is_benign_error(text: str) -> bool:
    return any(m in text for m in BENIGN_ERROR_MARKERS)


# "[077b4] 22-12-2026 11:39:54.824 ": PrintEngine's thread id and time, new on every line.
_LINE_STAMP = re.compile(r"^\[\w+\] \d\d-\d\d-\d{4} \d\d:\d\d:\d\d\.\d+ ")


def error_message(text: str) -> str:
    """What a PrintEngine line says, without its stamp: the same for every repeat."""
    return _LINE_STAMP.sub("", text)


@dataclass
class ErrorRecord:
    """One distinct PrintEngine error: its latest line and how often Meteor has sent it."""

    text: str
    last_t: float
    count: int = 1


def count_error(error_log: dict[str, ErrorRecord], t: float, text: str) -> None:
    rec = error_log.get(error_message(text))
    if rec is None:
        error_log[error_message(text)] = ErrorRecord(text, t)
    else:
        rec.text, rec.last_t = text, t
        rec.count += 1  # last: a reader that sees the new count sees the new line too


class MeteorError(RuntimeError):
    def __init__(self, cmd: str, result: str, response: Msg | None = None):
        super().__init__(f"{cmd} -> {result}")
        self.cmd, self.result, self.response = cmd, result, response or {}


class MeteorConnectionError(ConnectionError):
    pass


class _JsonStream:
    """Incremental decoder for back-to-back JSON objects on a TCP stream."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.buf = ""
        self._dec = json.JSONDecoder()

    def next(self, timeout: float | None) -> Msg:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            self.buf = self.buf.lstrip()
            if self.buf:
                try:
                    obj, end = self._dec.raw_decode(self.buf)
                    self.buf = self.buf[end:]
                    if isinstance(obj, dict):
                        return obj
                    log.warning("ignoring non-object JSON from Meteor: %r", obj)
                    continue
                except json.JSONDecodeError:
                    pass  # incomplete object; read more
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            if remaining == 0.0:
                raise TimeoutError("timed out waiting for Meteor response")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError as e:
                raise TimeoutError("timed out waiting for Meteor response") from e
            if not chunk:
                raise MeteorConnectionError("Meteor closed the connection")
            self.buf += chunk.decode(ENCODING, errors="replace")


@dataclass
class JobEventRecord:
    jobid: str
    state: str
    t: float = field(default_factory=time.time)


class MeteorClient:
    def __init__(
        self,
        host: str = "localhost",
        uplink_port: int = DEFAULT_UPLINK_PORT,
        downlink_port: int | None = DEFAULT_DOWNLINK_PORT,
        connect_timeout: float = 5.0,
        default_timeout: float = 10.0,
        listen: bool = True,
        sn_start: int | None = None,
    ):
        self.host, self.uplink_port, self.downlink_port = host, uplink_port, downlink_port
        self.connect_timeout, self.default_timeout = connect_timeout, default_timeout
        self._listen = listen and downlink_port is not None
        # sn must be unique per request; seed from time so restarts don't collide
        self._sn = itertools.count(
            # ms clock modulo 9e8: unique across restarts and always a positive int32
            sn_start if sn_start is not None else time.time_ns() // 1_000_000 % 900_000_000
        )
        self._up_lock = threading.Lock()
        self._up: socket.socket | None = None
        self._up_stream: _JsonStream | None = None
        self._down_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._cond = threading.Condition()
        self.job_events: dict[str, deque[JobEventRecord]] = defaultdict(lambda: deque(maxlen=50))
        self.errors: deque[tuple[float, str]] = deque(maxlen=200)
        # Every distinct error since connecting, by message. Meteor can repeat one line hundreds
        # of times a second, which pushes everything else out of ``errors``.
        self.error_log: dict[str, ErrorRecord] = {}
        self.downlink_connected = False
        self._callbacks: list[Callable[[Msg], None]] = []

    # ------------------------------------------------------------------ lifecycle
    def connect(self) -> MeteorClient:
        with self._up_lock:  # idempotent: concurrent callers must not open extra uplinks
            if self._up is None:
                self._connect_uplink()
        if self._listen and not self._down_thread:
            self._stop.clear()
            self._down_thread = threading.Thread(
                target=self._downlink_loop, name="meteor-downlink", daemon=True
            )
            self._down_thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        with self._up_lock:
            if self._up:
                try:
                    self._up.close()
                finally:
                    self._up = None
        if self._down_thread:
            self._down_thread.join(timeout=2)
            self._down_thread = None

    def __enter__(self) -> MeteorClient:
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def on_event(self, fn: Callable[[Msg], None]) -> Callable[[Msg], None]:
        """Register a callback for every downlink message (runs on the listener thread)."""
        self._callbacks.append(fn)
        return fn

    def _connect_uplink(self) -> None:
        s = socket.create_connection((self.host, self.uplink_port), timeout=self.connect_timeout)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._up, self._up_stream = s, _JsonStream(s)
        log.info("uplink connected %s:%s", self.host, self.uplink_port)

    # ------------------------------------------------------------------ core request
    def request(
        self, cmd: str, timeout: float | None = None, check: bool = True, **fields: Any
    ) -> Msg:
        """Send one uplink request and return its Ack (raises MeteorError if result != Success)."""
        sn = next(self._sn)
        msg: Msg = {"cmd": cmd, "sn": sn}
        msg.update({k: v for k, v in fields.items() if v is not None})
        payload = json.dumps(msg).encode(ENCODING)
        with self._up_lock:
            for attempt in (1, 2):
                try:
                    if self._up is None:
                        self._connect_uplink()
                    assert self._up is not None
                    self._up.sendall(payload)
                    log.debug(">> %s", msg)
                    resp = self._await_sn(sn, timeout or self.default_timeout)
                    break
                except (MeteorConnectionError, ConnectionError, OSError) as e:
                    # One reconnect attempt (MetPrint restarted, cable blip...). Only safe to
                    # resend idempotent queries; job-mutating commands are not retried.
                    self._drop_uplink()
                    if attempt == 2 or cmd in _NON_IDEMPOTENT:
                        raise MeteorConnectionError(f"{cmd}: {e}") from e
                    log.warning("uplink lost (%s); reconnecting", e)
        log.debug("<< %s", resp)
        if check and resp.get("result", "Success") != Result.Success:
            raise MeteorError(cmd, str(resp.get("result")), resp)
        return resp

    def _await_sn(self, sn: int, timeout: float) -> Msg:
        deadline = time.monotonic() + timeout
        assert self._up_stream is not None
        while True:
            obj = self._up_stream.next(max(0.01, deadline - time.monotonic()))
            if obj.get("cmd") == "ErrorMessage":
                if obj.get("sn") in (sn, -1, str(sn)):
                    raise MeteorError("ErrorMessage", obj.get("reason", "?"), obj)
                continue
            if str(obj.get("sn")) == str(sn):
                return obj
            log.warning("discarding unmatched uplink message %s", obj)

    def _drop_uplink(self) -> None:
        try:
            if self._up:
                self._up.close()
        finally:
            self._up = None

    # ------------------------------------------------------------------ downlink
    def _downlink_loop(self) -> None:
        backoff = 1.0
        assert self.downlink_port is not None
        while not self._stop.is_set():
            s: socket.socket | None = None
            try:
                s = socket.create_connection(
                    (self.host, self.downlink_port), timeout=self.connect_timeout
                )
                stream = _JsonStream(s)
                self.downlink_connected, backoff = True, 1.0
                log.info("downlink connected %s:%s", self.host, self.downlink_port)
                while not self._stop.is_set():
                    try:
                        msg = stream.next(timeout=1.0)
                    except TimeoutError:
                        continue
                    ack = DOWNLINK_ACKS.get(str(msg.get("cmd")))
                    if ack:  # ACK first: MetPrint withholds further events until acked
                        s.sendall(json.dumps({"cmd": ack, "sn": msg.get("sn")}).encode(ENCODING))
                    self._handle_downlink(msg)
            except (OSError, MeteorConnectionError) as e:
                self.downlink_connected = False
                if self._stop.is_set():
                    break
                log.warning("downlink unavailable (%s); retry in %.0fs", e, backoff)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 30.0)
            finally:
                self.downlink_connected = False
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass

    def _handle_downlink(self, msg: Msg) -> None:
        cmd = msg.get("cmd")
        if cmd == "PrintEngineError" and is_error_echo(str(msg.get("error", ""))):
            # MetIndustrial logs each downlink it sends ("### METEOR<--REMOTE {...}") and then
            # reports that log line as a NEW PrintEngineError: drop the echoes (already acked).
            return
        with self._cond:
            if cmd == "JobStateChanged":
                rec = JobEventRecord(str(msg.get("jobid", "")), str(msg.get("jobState", "")))
                self.job_events[rec.jobid].append(rec)
                if rec.state == JobEvent.JobAborted:
                    self.job_events["*"].append(rec)
            elif cmd == "PrintEngineError":
                text = str(msg.get("error", ""))
                now = time.time()
                self.errors.append((now, text))
                count_error(self.error_log, now, text)
                if is_benign_error(text):
                    log.info("PrintEngine (benign): %s", text)
                else:
                    log.error("PrintEngine: %s", text)
            self._cond.notify_all()
        for cb in list(self._callbacks):
            try:
                cb(msg)
            except Exception:  # never let a user callback kill the listener
                log.exception("downlink callback failed")

    # ================================================================== API: info
    def query_api(self) -> Msg:
        return self.request("QueryApiReq")

    def hdc_serial(self, pcc: int = 1, hdc: int = 1) -> Msg:
        return self.request("GetHdcSerialNumberReq", pccnum=pcc, hdcnum=hdc)

    def head_temperature(self, pcc: int = 1, hdc: int = 1, head: int = 1) -> float:
        """Reported head temperature in deg C (Meteor sends 1/10 deg steps)."""
        r = self.request("HeadTemperatureReq", pccId=pcc, hdcId=hdc, headId=head)
        return float(r["headTemperature"]) / 10.0

    def encoder(self) -> Msg:
        """FireFrequencyReq: {'frequency': Hz over last 1 s, 'pdcount', 'scanningabsxcount': px}."""
        return self.request("FireFrequencyReq", check=False)

    # ================================================================== API: jobs
    def add_job(
        self,
        jobid: str,
        filename: str,
        repeatnum: int = 1,
        *,
        priority: bool = False,
        xoffset: int | None = None,
        yoffset: int | None = None,
        yoffsetmode: str | None = None,
        jobname: str | None = None,
        timeout: float = 120.0,
        **extra: Any,
    ) -> Msg:
        """AddPrintJobReq for one job. 'filename' is either a name in the MetPrint hotfolder
        (without extension / _ClrN suffix) or a FULL PATH ON THE CONTROLLER PC (with extension)."""
        return self.request(
            "AddPrintJobReq",
            timeout=timeout,
            jobid=str(jobid),
            filename=filename,
            repeatnum=int(repeatnum),
            priorityprint=priority,
            xoffset=xoffset,
            yoffset=yoffset,
            yoffsetmode=yoffsetmode,
            jobname=jobname,
            **extra,
        )

    def add_jobs(self, jobs: Iterable[Msg], timeout: float = 300.0) -> Msg:
        return self.request("AddPrintJobReq", timeout=timeout, data=list(jobs))

    def operate(self, op: Operate | str, jobid: str = "", timeout: float = 30.0, **kw: Any) -> Msg:
        return self.request(
            "OperateJobReq", timeout=timeout, operate=str(Operate(op).value), jobid=jobid, **kw
        )

    def start(
        self, bidirectional: bool | None = None, first_scan_forwards: bool | None = None
    ) -> Msg:
        return self.operate(
            Operate.start,
            bidirectional=None if bidirectional is None else str(int(bidirectional)),
            firstscanforwards=None
            if first_scan_forwards is None
            else str(int(first_scan_forwards)),
        )

    def stop(self) -> Msg:
        return self.operate(Operate.stop)

    def pause(self) -> Msg:
        return self.operate(Operate.pause)

    def unpause(self) -> Msg:
        return self.operate(Operate.unpause)

    def delete_job(self, jobid: str) -> Msg:
        return self.operate(Operate.delete, jobid=jobid)

    def job_state(self, jobid: str) -> Msg:
        return self.request("PrintJobStateReq", check=False, jobId=jobid)

    def current_job_state(self) -> Msg:
        return self.request("CurrentPrintJobStateReq", check=False)

    def doc_state(self, jobid: str, doc: int = 0) -> Msg:
        return self.request("PrintJobSingleStateReq", check=False, jobId=jobid, docId=doc)

    def queue(self) -> list[str]:
        return [str(j) for j in self.request("JobQueueStateReq").get("jobIds", [])]

    def swath_details(self, jobid: str) -> Msg:
        """MetIndustrial only."""
        return self.request("MetIndustrialSwathDetailsReq", check=False, jobId=jobid)

    def wait_job(self, jobid: str, timeout: float = 600.0, poll: float = 0.25) -> str:
        """Block until the job set is printed (downlink events when available, else polling).
        Returns final state; raises TimeoutError / MeteorError on abort."""
        deadline = time.monotonic() + timeout
        started = time.time()
        while True:
            if self.downlink_connected:
                with self._cond:
                    ev = self.job_events.get(jobid)
                    if ev and ev[-1].state == JobEvent.JobSetComplete:
                        return str(JobState.Printed.value)
                    ab = self.job_events.get("*")
                    if ab and ab[-1].t >= started:
                        raise MeteorError("wait_job", JobEvent.JobAborted.value)
                    self._cond.wait(min(poll * 4, max(0.0, deadline - time.monotonic())))
            st = str(self.job_state(jobid).get("jobState"))
            if st == JobState.Printed:
                return str(st)
            if st in (JobState.Aborted, JobState.Failed, JobState.JobNotExist):
                raise MeteorError("wait_job", st)
            if time.monotonic() > deadline:
                raise TimeoutError(f"job {jobid} not printed within {timeout}s (state={st})")
            if not self.downlink_connected:
                time.sleep(poll)

    # ================================================================== API: print modes
    def define_print_mode(
        self,
        name: str,
        xdpi: int = 0,
        bpp: int = 0,
        select_now: bool = False,
        copies_per_pcc: list[int] | None = None,
    ) -> Msg:
        return self.request(
            "DefinePrintModeReq",
            Name=name,
            XDpi=xdpi,
            BitsPerPixel=bpp,
            SelectNow=select_now,
            CopiesPerPcc=copies_per_pcc,
        )

    def select_print_mode(self, name: str) -> Msg:
        return self.request("SelectPrintModeReq", Name=name)

    def get_print_mode(self) -> str:
        return str(self.request("GetPrintModeReq").get("name", ""))

    # ================================================================== API: calibration
    def get_calibration(self) -> Msg:
        return self.request("GetCalibrationReq")

    def update_calibration(self, **sections: Any) -> Msg:
        """Sections: MissingNozzles, HeadPositions, HeadVoltages, PlanePositions, ImagePositions,
        ColourBalances, StitchBalance, StitchAdjust (see docs for string formats).
        Returns CommandUnavailable while the MetPrint Setup window is open."""
        return self.request("UpdateCalibrationReq", **sections)

    def set_missing_nozzles(self, plane_to_nozzles: dict[int, list[tuple[int, int]]]) -> Msg:
        """{plane: [(head, nozzle), ...]} -> MissingNozzles '{"1": "1:50,2:2300"}'."""
        spec = {str(p): ",".join(f"{h}:{n}" for h, n in lst) for p, lst in plane_to_nozzles.items()}
        return self.update_calibration(MissingNozzles=spec)

    def set_head_voltages(self, plane: int, head: int, volts: list[float | None]) -> Msg:
        v = ",".join("" if x is None else f"{x:g}" for x in volts)
        return self.update_calibration(HeadVoltages={str(plane): {str(head): v}})

    # ================================================================== API: signals
    def set_signal(
        self,
        sig: Sig | int,
        state: int,
        pcc: int = 0,
        hdc: int = 0,
        xaddr: int = 0,
        blocking: bool = True,
        timeout: float = 10.0,
    ) -> Msg:
        """SetSignalReq == PiSetAndValidateSignal. With blocking=True the PrintEngine return code is
        in 'setsignalrval' (0 == RVAL_OK) / 'setsignalrvalStr'."""
        r = self.request(
            "SetSignalReq",
            timeout=timeout,
            signalid=signal_id(sig, pcc, hdc, xaddr),
            signalstate=int(state),
            **{"async": not blocking},
        )
        if blocking and r.get("setsignalrval", 0) not in (0, -1):
            raise MeteorError(
                f"SetSignal({Sig(sig).name if sig in Sig._value2member_map_ else sig})",
                r.get("setsignalrvalStr") or str(r.get("setsignalrval")),
                r,
            )
        return r

    def spit(self, count: int = 100, pcc: int = 0, hdc: int = 0, waveform: int = 0) -> Msg:
        """Fire every nozzle 'count' times (1..65535) at the tickle/spit frequency.
        pcc=0,hdc=0 -> all configured heads. waveform: 0 = current printing WF, 255 = reload WF,
        1..100 = temporary spit waveform index (Xaar only; NOT allowed while a job is running).
        Only call this while the carriage is parked over the spittoon."""
        if not 1 <= count <= 65535:
            raise ValueError("spit count must be 1..65535")
        return self.set_signal(Sig.SPIT, count, pcc, hdc, xaddr=waveform)

    def set_spit_frequency(self, hz: int, pcc: int = 0) -> Msg:
        """SIG_SET_TICKLE_FREQ: applies to spit AND idle tickle, 82 Hz..100 kHz (head may limit)."""
        return self.set_signal(Sig.SET_TICKLE_FREQ, int(hz), pcc, 0)

    def set_idle_tickle(self, enabled: bool, pcc: int = 0, hdc: int = 1) -> Msg:
        return self.set_signal(Sig.ENABLETICKLE, int(enabled), pcc, hdc)

    def force_white(self, on: bool, pcc: int = 1, hdc: int = 1, rows_mask: int = 0) -> Msg:
        """Blank a head (or rows via rows_mask, head-type specific) even mid-job."""
        return self.set_signal(Sig.FORCEWHITE, int(on), pcc, hdc, xaddr=rows_mask)

    def set_output(self, output: int, state: bool, pcc: int = 1, hdc: int = 0) -> Msg:
        """Drive general-purpose output 1..4. hdc=0 -> PCC output; else HDC output (sets OEN)."""
        if hdc:
            self.set_signal(Sig.OEN1 + output - 1, 1, pcc, hdc)
        return self.set_signal(Sig.OUT1 + output - 1, int(state), pcc, hdc)

    def force_pd(self, pcc: int = 0) -> Msg:
        return self.set_signal(Sig.FORCEPD, 0, pcc, 0)

    def head_power(self, on: bool, pcc: int = 1, hdc: int = 0) -> Msg:
        return self.set_signal(Sig.HDPOWER, int(on), pcc, hdc)

    def power_watchdog(self, seconds: int) -> Msg:
        """Heads power off unless this is re-sent within 'seconds' (0 disables, max 65)."""
        return self.set_signal(Sig.HDPWR_SET_WDT, int(seconds), 0, 0)

    def shutdown_app(self) -> Msg:
        return self.request("ShutdownReq")


# Commands that change machine state: never silently re-sent after a reconnect.
_NON_IDEMPOTENT = {
    "AddPrintJobReq",
    "OperateJobReq",
    "SetSignalReq",
    "UpdateCalibrationReq",
    "DefinePrintModeReq",
    "SelectPrintModeReq",
    "RemovePrintModeReq",
    "ShutdownReq",
    "PrintOnDemandIdReq",
    "PrintOnDemandRotateReq",
    "PrintOnDemandFastMaskReq",
    "MetScanAddPrintJobReq",
}
