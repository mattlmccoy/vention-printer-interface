"""
Meteor Remote API (MRA) protocol definitions.

Transcribed from MeteorRemoteApi.chm (Meteor v4.8.33560.42) and the bundled
sample scripts. Wire format: bare UTF-8 JSON objects over TCP, no framing or
delimiter; several objects can arrive in one recv(), so decode with
json.JSONDecoder.raw_decode in a loop.

  uplink   (client -> MetPrint/MetIndustrial request, Ack reply)  default port 5555
  downlink (MetPrint -> client unsolicited events, client Acks)  default port 5556

Every uplink request carries 'cmd' and an integer 'sn' (unique per request);
the matching xxxAck reflects the same 'sn' and a string 'result'.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum

DEFAULT_UPLINK_PORT = 5555
DEFAULT_DOWNLINK_PORT = 5556
ENCODING = "utf-8"  # must match MetPrint setup window (default UTF-8)


class Result(StrEnum):
    """'result' strings in uplink Ack messages (ResponseTypes)."""

    Success = "Success"
    JobExist = "JobExist"
    FileNotExist = "FileNotExist"
    WrongParam = "WrongParam"
    JobIdNotFound = "JobIdNotFound"
    FileWrongBpp = "FileWrongBpp"
    FileWrongFormat = "FileWrongFormat"
    RipNotAvailable = "RipNotAvailable"
    ScreenNotAvailable = "ScreenNotAvailable"
    PreloadImageStoreFull = "PreloadImageStoreFull"
    AddJobTimeout = "AddJobTimeout"
    PreloadWriteFailed = "PreloadWriteFailed"
    JobAlreadyStarted = "JobAlreadyStarted"
    CommandUnavailable = "CommandUnavailable"
    JobOperationTimeout = "JobOperationTimeout"
    JobStillBuffered = "JobStillBuffered"
    PrintModeNotFound = "PrintModeNotFound"
    CommandNotSupported = "CommandNotSupported"
    HeadIdNotExist = "HeadIdNotExist"
    WrongParamType = "WrongParamType"
    FileTooWideForImageStore = "FileTooWideForImageStore"
    PreloadImageStoreNotReady = "PreloadImageStoreNotReady"
    FileExist = "FileExist"
    WrongFirstPage = "WrongFirstPage"
    WrongLastPage = "WrongLastPage"
    TooShortForSeamlessRepeat = "TooShortForSeamlessRepeat"


class JobState(StrEnum):
    """'jobState' in PrintJobStateAck / CurrentPrintJobStateAck (uplink polling)."""

    Pending = "Pending"
    Printing = "Printing"
    Printed = "Printed"
    Failed = "Failed"  # currently unused by MetPrint
    Aborted = "Aborted"
    JobNotExist = "JobNotExist"


class JobEvent(StrEnum):
    """'jobState' in the downlink JobStateChanged message (a DIFFERENT enum)."""

    JobSetActive = "JobSetActive"
    JobSetComplete = "JobSetComplete"
    JobAborted = "JobAborted"  # not tied to a job: all active job sets aborted
    JobAdded = "JobAdded"
    Invalid = "Invalid"


class DocState(StrEnum):
    """'docState' in PrintJobSingleStateAck."""

    InImageStore = "InImageStore"
    Pending = "Pending"
    BufferedToHardware = "BufferedToHardware"
    ReadyToPrint = "ReadyToPrint"
    StartedPrinting = "StartedPrinting"
    Printed = "Printed"
    DocIdOutOfRange = "DocIdOutOfRange"
    JobIdNotFound = "JobIdNotFound"


class Operate(StrEnum):
    """'operate' values for OperateJobReq."""

    start = "start"
    stop = "stop"
    pause = "pause"
    unpause = "unpause"
    delete = "delete"
    skipdocmode0 = "skipdocmode0"
    skipdocmode1 = "skipdocmode1"


class TileMode(StrEnum):
    FullImage = "FullImage"
    SingleTile = "SingleTile"
    Random = "Random"
    Sequential = "Sequential"
    Incremental = "Incremental"


class Sig(IntEnum):
    """Ttp.Meteor.SigTypes -- low byte of the SetSignalReq 'signalid'."""

    OUT1 = 0
    OUT2 = 1
    OUT3 = 2
    OUT4 = 3
    OEN1 = 4
    OEN2 = 5
    OEN3 = 6
    OEN4 = 7
    HDPOWER = 8
    PCLOCK = 9
    PDINTERVAL = 10
    SPIT = 11
    TTEST = 12
    VREG = 13
    FORCEPD = 14
    ENABLEPD = 15
    ENABLESCAN = 16
    ENABLETICKLE = 17
    START_FEEDBACK = 18
    UART = 19
    DEBUG_CONTROL = 20
    RUN_PCC_TEST = 21
    STEPPER = 22
    PDSKIP = 23
    LENGTH_ADJUST = 24
    SET_TICKLE_FREQ = 25
    FORCEWHITE = 26
    ADVANCE = 27
    CONFIG_HEAD_SCANDIR = 28
    UPDATEINTERNALENCODER = 29
    TOGGLE_MENISCUS = 30
    HDPWR_SET_WDT = 31
    UPDATE_SORT_TIMING = 37
    FIREOUT_CONTROL = 38
    FORCE_HEAD_VOLTAGE = 39
    SKIP_DOC = 40
    DLASE_CTRL = 41
    PD_REPEAT = 42
    CLEAR_PD_COUNT = 43
    INT_PD_COUNT_MAX = 44  # deprecated
    SET_HOME_OFFSET_PX = 45
    PCC_DATACAP_CONTROL = 46
    STATUS_UPDATE_MS = 47


def signal_id(sig: Sig | int, pcc: int = 0, hdc: int = 0, xaddr: int = 0) -> int:
    """Pack a SetSignalReq signalid: xaddr[31:24] | pcc[23:16] | hdc[15:8] | sig[7:0]."""
    for name, v in (("xaddr", xaddr), ("pcc", pcc), ("hdc", hdc), ("sig", int(sig))):
        if not 0 <= v <= 0xFF:
            raise ValueError(f"{name}={v} out of range 0..255")
    return (xaddr << 24) | (pcc << 16) | (hdc << 8) | int(sig)


# Downlink event -> required acknowledge command
DOWNLINK_ACKS = {
    "JobStateChanged": "JobStateChangedAck",
    "PrintEngineError": "PrintEngineErrorAck",
    "MetScanJobQueueChanged": "MetScanJobQueueChangedAck",
}
