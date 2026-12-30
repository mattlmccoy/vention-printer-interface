"""Meteor Remote API client, spit scheduler and adapter, against a fake MetPrint TCP server.

The fake speaks the documented wire format: bare JSON objects, no delimiter, replies matched on
'sn'. It deliberately splits replies across TCP writes and glues downlink events together, since
MetPrint gives no framing guarantees.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from vention_printer_interface.control.meteor import MeteorAdapter
from vention_printer_interface.control.meteor_remote_adapter import RemoteApiMeteorAdapter
from vention_printer_interface.jobs.store import load_job
from vention_printer_interface.meteor_remote import (
    MeteorClient,
    MeteorError,
    Sig,
    SpitInterlockError,
    SpitPolicy,
    SpitScheduler,
    signal_id,
)


class FakeMetPrint:
    def __init__(self) -> None:
        self.received: list[dict] = []
        self.acks: list[dict] = []
        self.docs: dict[int, str] = {}
        self.temp_tenths = 402
        self.hotfolder_indexed = False  # answer FileExist to a full path, like the lab
        self.queued: list[str] = []  # job ids in MetPrint's queue (a printed job leaves it)
        self._up = socket.create_server(("127.0.0.1", 0))
        self._dn = socket.create_server(("127.0.0.1", 0))
        self.up_port = self._up.getsockname()[1]
        self.dn_port = self._dn.getsockname()[1]
        self._dn_conn: socket.socket | None = None
        self._dn_ready = threading.Event()
        threading.Thread(target=self._serve_up, daemon=True).start()
        threading.Thread(target=self._serve_dn, daemon=True).start()

    def _reply(self, m: dict) -> dict:
        cmd, sn = m["cmd"], m["sn"]
        base = {"cmd": cmd.replace("Req", "Ack"), "sn": sn, "result": "Success"}
        if cmd == "BogusReq":
            return {"cmd": "ErrorMessage", "sn": sn, "reason": "BadCmd", "result": "WrongParam"}
        if cmd == "HeadTemperatureReq":
            base["headTemperature"] = self.temp_tenths
        if cmd == "PrintJobSingleStateReq":
            base["docState"] = self.docs.get(m["docId"], "Pending")
        if cmd == "SetSignalReq":
            base.update(setsignalrval=0, setsignalrvalStr="RVAL_OK")
        if cmd == "AddPrintJobReq" and m.get("jobid") == "dup":
            base["result"] = "JobExist"
        fn = str(m.get("filename", ""))
        if cmd == "AddPrintJobReq" and self.hotfolder_indexed and ("/" in fn or "\\" in fn):
            base["result"] = "FileExist"  # MetIndustrial: the file is already in its hot folder
        if cmd == "AddPrintJobReq" and base["result"] == "Success":
            self.queued.append(str(m.get("jobid", "")))
        if cmd == "OperateJobReq" and m.get("operate") == "delete":
            if m.get("jobid") in self.queued:
                self.queued.remove(m["jobid"])
            else:  # MetIndustrial: "JobId '…' only exists in the print history in OperateJobReq"
                base["result"] = "JobIdNotFound"
        if cmd == "JobQueueStateReq":
            base["jobIds"] = list(self.queued)
        return base

    def _serve_up(self) -> None:
        conn, _ = self._up.accept()
        dec, buf = json.JSONDecoder(), ""
        while True:
            data = conn.recv(4096)
            if not data:
                return
            buf += data.decode()
            while buf.strip():
                try:
                    m, end = dec.raw_decode(buf.lstrip())
                except json.JSONDecodeError:
                    break
                buf = buf.lstrip()[end:]
                self.received.append(m)
                out = json.dumps(self._reply(m)).encode()
                conn.sendall(out[:7])  # split across TCP writes
                time.sleep(0.01)
                conn.sendall(out[7:])

    def _serve_dn(self) -> None:
        self._dn_conn, _ = self._dn.accept()
        self._dn_ready.set()
        dec, buf = json.JSONDecoder(), ""
        while True:
            data = self._dn_conn.recv(4096)
            if not data:
                return
            buf += data.decode()
            while buf.strip():
                try:
                    m, end = dec.raw_decode(buf.lstrip())
                except json.JSONDecodeError:
                    break
                buf = buf.lstrip()[end:]
                self.acks.append(m)

    def push(self, *events: dict) -> None:
        assert self._dn_ready.wait(3)
        assert self._dn_conn is not None
        self._dn_conn.sendall("".join(json.dumps(e) for e in events).encode())  # glued together


@pytest.fixture()
def fake() -> FakeMetPrint:
    return FakeMetPrint()


@pytest.fixture()
def client(fake: FakeMetPrint):
    mc = MeteorClient("127.0.0.1", fake.up_port, fake.dn_port, default_timeout=3).connect()
    yield mc
    mc.close()


def test_signal_id_packing() -> None:
    assert signal_id(Sig.OUT4, pcc=2) == 0x00020003  # the MRA_SetSignal.py docstring example
    assert signal_id(Sig.SPIT, 0, 0, xaddr=255) == 0xFF00000B
    with pytest.raises(ValueError):
        signal_id(Sig.SPIT, pcc=300)


def test_request_matches_sn_and_reassembles_split_json(
    client: MeteorClient, fake: FakeMetPrint
) -> None:
    assert client.head_temperature(1, 1, 1) == pytest.approx(40.2)
    assert fake.received[-1]["cmd"] == "HeadTemperatureReq"
    assert fake.received[-1]["pccId"] == 1


def test_error_results_raise(client: MeteorClient) -> None:
    with pytest.raises(MeteorError) as ei:
        client.add_job("dup", "X")
    assert ei.value.result == "JobExist"
    with pytest.raises(MeteorError):
        client.request("BogusReq")


def test_spit_sends_sig_spit_all_heads(client: MeteorClient, fake: FakeMetPrint) -> None:
    client.spit(500)
    m = fake.received[-1]
    assert m["cmd"] == "SetSignalReq" and m["signalid"] == int(Sig.SPIT) and m["signalstate"] == 500
    assert m["async"] is False
    with pytest.raises(ValueError):
        client.spit(0)


def test_downlink_events_are_acked_and_wake_wait_job(
    client: MeteorClient, fake: FakeMetPrint
) -> None:
    deadline = time.time() + 3
    while not client.downlink_connected and time.time() < deadline:
        time.sleep(0.02)
    threading.Timer(
        0.2,
        fake.push,
        args=(
            {"cmd": "JobStateChanged", "sn": 1000000, "jobid": "J1", "jobState": "JobSetActive"},
            {"cmd": "PrintEngineError", "sn": 1000001, "error": "head fault"},
            {"cmd": "JobStateChanged", "sn": 1000002, "jobid": "J1", "jobState": "JobSetComplete"},
        ),
    ).start()
    assert client.wait_job("J1", timeout=3) == "Printed"
    time.sleep(0.1)
    assert [a["cmd"] for a in fake.acks] == [
        "JobStateChangedAck",
        "PrintEngineErrorAck",
        "JobStateChangedAck",
    ]
    assert [a["sn"] for a in fake.acks] == [1000000, 1000001, 1000002]
    assert client.errors[-1][1] == "head fault"


def test_spit_scheduler_policy_and_interlock() -> None:
    now = [0.0]
    pos = [5.0]
    calls: list[tuple[int, int]] = []
    s = SpitScheduler(
        SpitPolicy(count=300, every_n_layers=3, max_idle_s=10, spittoon_mm=5.0),
        spit_fn=lambda c, w: calls.append((c, w)),
        position_fn=lambda: pos[0],
        clock=lambda: now[0],
    )
    assert s.spit_if_due(1) is not None and "prime" in s.history[-1].reason
    s.note_fired()
    s.note_layer()
    assert s.spit_if_due(2) is None  # 1 layer, not idle
    now[0] = 11.0
    assert "idle" in (s.due() or "")
    pos[0] = 400.0  # over the bed
    with pytest.raises(SpitInterlockError):
        s.spit_if_due(2)
    assert len(calls) == 1
    pos[0] = 5.5
    s.spit_if_due(2)
    assert calls == [(300, 0), (300, 0)]


def _job(root: Path, layers: int = 3):
    d = root / "20261208_000000_T"
    d.mkdir()
    (d / "job_info.json").write_text(
        json.dumps({"job_name": "T", "layer_count": layers, "dpi": 720})
    )
    for n in range(1, layers + 1):
        Image.new("L", (40, 10), 255).save(d / f"T_Page{n}_Clr1.tif", compression="tiff_lzw")
    return load_job(d)


def test_adapter_arm_confirm_and_protocol(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    job = _job(tmp_path)
    a = RemoteApiMeteorAdapter(client, trigger="force_pd", temp_range_c=(35.0, 45.0))
    assert isinstance(a, MeteorAdapter)
    st = a.status(job)
    assert st.ready, st.detail
    jobid = a.arm(job)
    add = next(m for m in fake.received if m["cmd"] == "AddPrintJobReq")
    assert add["filename"].endswith("T_Page1_Clr1.tif") and add["lastpage"] == 3
    assert fake.received[-1] == {
        "cmd": "OperateJobReq",
        "sn": fake.received[-1]["sn"],
        "operate": "start",
        "jobid": "",
    }
    a.fire_layer(1)
    assert fake.received[-1]["signalid"] == int(Sig.FORCEPD)
    fake.docs[0] = "Printed"
    assert a.confirm_layer(1).state == "Printed"
    with pytest.raises(MeteorError):
        a.confirm_layer(2, timeout=0.3)  # missed trigger is caught, not silently shifted
    a.end_job()
    assert [m["operate"] for m in fake.received[-2:]] == ["stop", "delete"]
    assert fake.received[-1]["jobid"] == jobid


def test_end_job_does_not_delete_a_job_meteor_already_moved_to_history(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    # 2026-12-10, lab: after the last page printed, MetIndustrial had moved the job to its print
    # history, so the end-of-print delete logged "JobId '…' only exists in the print history".
    a = RemoteApiMeteorAdapter(client, trigger="force_pd", temp_range_c=(35.0, 45.0))
    a.arm(_job(tmp_path, 3))
    fake.queued.clear()  # printed: Meteor moved it to history
    a.end_job()
    ops = [m.get("operate") for m in fake.received if m["cmd"] == "OperateJobReq"]
    assert ops[-1] == "stop" and "delete" not in ops
    assert a.jobid is None


def test_adapter_not_ready_when_head_cold(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    fake.temp_tenths = 250
    a = RemoteApiMeteorAdapter(client, temp_range_c=(35.0, 45.0))
    st = a.status(_job(tmp_path))
    assert not st.ready and "25.0" in st.detail


def test_error_echoes_dropped_and_benign_errors_flagged(
    client: MeteorClient, fake: FakeMetPrint
) -> None:
    from vention_printer_interface.meteor_remote.client import is_benign_error

    deadline = time.time() + 3
    while not client.downlink_connected and time.time() < deadline:
        time.sleep(0.02)
    real = "[04994] 08-12-2026 11:26:11.086 [APP] *** Invalid row in GetVDefault"
    echo = ("[04994] 08-12-2026 11:26:11.340 [APP] ### METEOR<--REMOTE "
            '{"cmd":"PrintEngineError","sn":1000021,"error":"' + real + '"}')
    fake.push({"cmd": "PrintEngineError", "sn": 1, "error": real},
              {"cmd": "PrintEngineError", "sn": 2, "error": echo},
              {"cmd": "PrintEngineError", "sn": 3, "error": "head 1 over temperature"})
    deadline = time.time() + 3
    while len(fake.acks) < 3 and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)
    assert [a["sn"] for a in fake.acks] == [1, 2, 3]  # echoes are still acknowledged
    assert [e[1] for e in client.errors] == [real, "head 1 over temperature"]
    assert is_benign_error(real) and not is_benign_error("head 1 over temperature")


def test_adapter_queues_every_stroke_of_a_two_stroke_job(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    """A job with pages_per_layer 2 queues both strokes of every layer (pages 1..4 for 2 layers)
    and confirms layer k pass p as document (k-1)*2 + p."""
    d = tmp_path / "20261209_000000_T2"
    d.mkdir()
    (d / "job_info.json").write_text(
        json.dumps(
            {"job_name": "T2", "layer_count": 2, "dpi": 720, "multipass": 2, "pages_per_layer": 2}
        )
    )
    for n in range(1, 5):
        Image.new("L", (40, 10), 255).save(d / f"T2_Page{n}_Clr1.tif", compression="tiff_lzw")
    job = load_job(d)
    a = RemoteApiMeteorAdapter(client, temp_range_c=(35.0, 45.0))
    assert "pages per layer" not in a.status(job).detail
    a.arm(job)
    add = next(m for m in fake.received if m["cmd"] == "AddPrintJobReq")
    assert add["firstpage"] == 1 and add["lastpage"] == 4
    assert add["filename"].endswith("T2_Page1_Clr1.tif")
    asked: list[int] = []
    orig = client.doc_state

    def doc_state(jobid: str, doc: int) -> dict[str, Any]:
        asked.append(doc)
        return {"docState": "Printed"}

    client.doc_state = doc_state  # type: ignore[method-assign]
    try:
        a.confirm_layer(1, timeout=1, pass_no=0)
        a.confirm_layer(1, timeout=1, pass_no=1)
        a.confirm_layer(2, timeout=1, pass_no=1)
    finally:
        client.doc_state = orig  # type: ignore[method-assign]
    assert asked == [0, 1, 3]


def test_hotfolder_group_names() -> None:
    from vention_printer_interface.control.meteor_remote_adapter import hotfolder_group

    page = "C:\\HF\\PASSTEST_ORDER\\PASSTEST_ORDER_Page1_Clr1.tif"
    assert hotfolder_group(page) == "PASSTEST_ORDER"
    assert hotfolder_group("/x/NAME_Clr2.tif") == "NAME"
    assert hotfolder_group("A_Page_B_Page12_Clr1.tiff") == "A_Page_B"


def test_arm_queues_by_group_name_when_the_file_is_in_the_hot_folder(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    """Seen on the lab (MetIndustrial's hot folder = VPI's jobs root, subfolders searched): a full
    path answers FileExist and nothing is queued. Arm retries by group name, same id and pages."""
    fake.hotfolder_indexed = True
    job = _job(tmp_path)
    a = RemoteApiMeteorAdapter(client, temp_range_c=(35.0, 45.0))
    jobid = a.arm(job)
    adds = [m for m in fake.received if m["cmd"] == "AddPrintJobReq"]
    assert [x["filename"] for x in adds][1:] == ["T"] and adds[0]["filename"].endswith(".tif")
    assert {x["jobid"] for x in adds} == {jobid}
    assert (adds[1]["firstpage"], adds[1]["lastpage"]) == (1, 3)
    assert a.queued_as == "T"
    assert fake.received[-1]["cmd"] == "OperateJobReq" and fake.received[-1]["operate"] == "start"


def test_arm_refuses_a_group_name_the_hot_folder_holds_twice(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    fake.hotfolder_indexed = True
    job = _job(tmp_path)
    other = tmp_path / "_archive" / "old_T"
    other.mkdir(parents=True)
    Image.new("L", (40, 10), 255).save(other / "T_Page1_Clr1.tif")
    (tmp_path / "_archive" / "TX").mkdir()
    Image.new("L", (40, 10), 255).save(tmp_path / "_archive" / "TX" / "TX_Page1_Clr1.tif")
    a = RemoteApiMeteorAdapter(client, temp_range_c=(35.0, 45.0),
                               hotfolder_roots_fn=lambda: [tmp_path])
    with pytest.raises(MeteorError, match="more than one file group named T ") as ei:
        a.arm(job)
    assert "old_T" in str(ei.value) and "TX" not in str(ei.value)
    assert [m["cmd"] for m in fake.received].count("AddPrintJobReq") == 1
    assert not any(m["cmd"] == "OperateJobReq" for m in fake.received)
    assert a.jobid is None


def test_every_queued_job_is_centred_across_the_head(
    client: MeteorClient, fake: FakeMetPrint, tmp_path: Path
) -> None:
    """2026-12-12: parts must land on the cylinder's centre across the print bar for every page
    size. Meteor centres when yoffsetmode is unset (Remote API 4.8: "centre" or "top", default
    "centre") — we say so explicitly so no MetPrint setting or version default can top-align it.
    Both queue paths: full path, and the hot-folder group-name retry."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    RemoteApiMeteorAdapter(client, temp_range_c=(35.0, 45.0)).arm(_job(tmp_path / "a"))
    fake.hotfolder_indexed = True
    RemoteApiMeteorAdapter(client, temp_range_c=(35.0, 45.0)).arm(_job(tmp_path / "b"))
    adds = [m for m in fake.received if m["cmd"] == "AddPrintJobReq"]
    assert len(adds) == 3  # one direct, then FileExist + group-name retry
    assert all(m.get("yoffsetmode") == "centre" for m in adds), [m.get("yoffsetmode") for m in adds]


def test_error_log_counts_repeats_and_never_loses_a_distinct_error(client: MeteorClient) -> None:
    """2026-12-21: one TIFF failure logged 1.4 million times overnight filled the 200-line buffer
    between two reads, so another error in the same burst could be dropped unseen."""
    client._handle_downlink({"cmd": "PrintEngineError", "error": "head 1 over temperature"})
    for ms in range(500):
        line = f"[077b4] 22-12-2026 11:39:54.{ms:03d} *** CTiffLoader::Open() Failed to open file"
        client._handle_downlink({"cmd": "PrintEngineError", "error": line})
    log = client.error_log
    assert {k: r.count for k, r in log.items()} == {
        "head 1 over temperature": 1, "*** CTiffLoader::Open() Failed to open file": 500}
    assert log["*** CTiffLoader::Open() Failed to open file"].text == line  # the latest line
