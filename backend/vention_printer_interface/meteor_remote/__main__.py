"""Command-line tool for the Meteor Remote API.

    uv run python -m vention_printer_interface.meteor_remote --host localhost status
    uv run python -m vention_printer_interface.meteor_remote spit --count 300
    uv run python -m vention_printer_interface.meteor_remote listen

Host defaults to $METEOR_HOST or localhost. Run it on the controller PC, or from another PC that can
reach the controller PC's ports 5555 (uplink) and 5556 (downlink).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

from .client import MeteorClient, MeteorError
from .protocol import Sig


def _dump(obj: object) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="meteor", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--host", default=os.environ.get("METEOR_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("METEOR_PORT", 5555)))
    ap.add_argument(
        "--downlink-port", type=int, default=int(os.environ.get("METEOR_DL_PORT", 5556))
    )
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("api", help="QueryApiReq: list supported commands")
    st = sub.add_parser("status", help="temperature, encoder, queue, current job, print mode")
    st.add_argument("--pcc", type=int, default=1)
    st.add_argument("--hdc", type=int, default=1)
    st.add_argument("--head", type=int, default=1)

    sp = sub.add_parser("spit", help="SIG_SPIT on all heads (carriage MUST be over the spittoon)")
    sp.add_argument("--count", type=int, default=200)
    sp.add_argument("--pcc", type=int, default=0)
    sp.add_argument("--hdc", type=int, default=0)
    sp.add_argument("--freq", type=int, help="set spit/tickle frequency first (Hz)")

    tk = sub.add_parser("tickle", help="enable/disable idle tickle")
    tk.add_argument("state", choices=["on", "off"])
    tk.add_argument("--hdc", type=int, default=1)

    ad = sub.add_parser("add", help="AddPrintJobReq")
    ad.add_argument("jobid")
    ad.add_argument("filename", help="hotfolder name, or full path ON THE CONTROLLER PC")
    ad.add_argument("--repeat", type=int, default=1)
    ad.add_argument("--first", type=int)
    ad.add_argument("--last", type=int)
    ad.add_argument("--start", action="store_true", help="also start the queue")

    for name in ("start", "stop", "pause", "unpause"):
        sub.add_parser(name)
    for name in ("delete", "job", "wait"):
        p = sub.add_parser(name)
        p.add_argument("jobid")
        if name == "wait":
            p.add_argument("--timeout", type=float, default=600)
    dc = sub.add_parser("doc", help="state of one page/document in a job set")
    dc.add_argument("jobid")
    dc.add_argument("doc", type=int, help="0-based document index")

    sg = sub.add_parser("signal", help="raw SetSignalReq")
    sg.add_argument("sig", help="name (SPIT, FORCEPD, OUT1...) or number")
    sg.add_argument("state", type=lambda x: int(x, 0))
    sg.add_argument("--pcc", type=int, default=0)
    sg.add_argument("--hdc", type=int, default=0)
    sg.add_argument("--xaddr", type=int, default=0)

    sub.add_parser("calibration", help="GetCalibrationReq")
    sub.add_parser("listen", help="print downlink events until Ctrl+C")
    raw = sub.add_parser("raw", help="send any command: raw CmdName '{\"field\": 1}'")
    raw.add_argument("name")
    raw.add_argument("fields", nargs="?", default="{}")

    a = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    listen = a.cmd in ("listen", "wait")
    mc = MeteorClient(a.host, a.port, a.downlink_port, listen=listen)
    try:
        mc.connect()
        if a.cmd == "api":
            _dump(mc.query_api())
        elif a.cmd == "status":
            out: dict[str, object] = {"host": a.host}
            for key, fn in (
                ("head_temp_C", lambda: mc.head_temperature(a.pcc, a.hdc, a.head)),
                ("encoder", mc.encoder),
                ("queue", mc.queue),
                ("current_job", mc.current_job_state),
                ("print_mode", mc.get_print_mode),
            ):
                try:
                    out[key] = fn()
                except (MeteorError, TimeoutError) as e:
                    out[key] = f"unavailable: {e}"
            _dump(out)
        elif a.cmd == "spit":
            if a.freq:
                mc.set_spit_frequency(a.freq)
            _dump(mc.spit(a.count, a.pcc, a.hdc))
        elif a.cmd == "tickle":
            _dump(mc.set_idle_tickle(a.state == "on", 0, a.hdc))
        elif a.cmd == "add":
            _dump(mc.add_job(a.jobid, a.filename, a.repeat, firstpage=a.first, lastpage=a.last))
            if a.start:
                _dump(mc.start())
        elif a.cmd in ("start", "stop", "pause", "unpause"):
            _dump(getattr(mc, a.cmd)())
        elif a.cmd == "delete":
            _dump(mc.delete_job(a.jobid))
        elif a.cmd == "job":
            _dump(mc.job_state(a.jobid))
        elif a.cmd == "doc":
            _dump(mc.doc_state(a.jobid, a.doc))
        elif a.cmd == "wait":
            time.sleep(0.5)  # give the downlink a moment to attach
            print(mc.wait_job(a.jobid, a.timeout))
        elif a.cmd == "signal":
            sig = Sig[a.sig.upper().removeprefix("SIG_")] if not a.sig.isdigit() else int(a.sig)
            _dump(mc.set_signal(sig, a.state, a.pcc, a.hdc, a.xaddr))
        elif a.cmd == "calibration":
            _dump(mc.get_calibration())
        elif a.cmd == "raw":
            _dump(mc.request(a.name, check=False, **json.loads(a.fields)))
        elif a.cmd == "listen":
            mc.on_event(lambda m: print(json.dumps(m), flush=True))
            print(f"listening on {a.host}:{a.downlink_port} (Ctrl+C to stop)", file=sys.stderr)
            while True:
                time.sleep(1)
    except MeteorError as e:
        print(f"Meteor error: {e}", file=sys.stderr)
        _dump(e.response)
        return 2
    except (ConnectionError, TimeoutError, OSError) as e:
        print(
            f"Cannot reach Meteor at {a.host}:{a.port}: {e}\n"
            "Is MetPrint running with Setup > System Configuration > Meteor Remote API > "
            "'Accept TCP Commands' ticked, and is the port open in Windows Firewall?",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        pass
    finally:
        mc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
