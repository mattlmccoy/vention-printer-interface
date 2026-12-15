"""vpi-serve: run the operator (API + built UI) on 127.0.0.1:8020 (8000 = FLIR, 8010 = T&C)."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
from pathlib import Path
from typing import Literal

import uvicorn

from vention_printer_interface.api.app import create_app
from vention_printer_interface.relay import LabLink, create_relay_app


def passcode_file() -> Path:
    return Path.home() / ".config" / "vention-printer-interface" / "remote-passcode"


def save_passcode(code: str) -> None:
    p = passcode_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(code.strip())
    p.chmod(0o600)


def load_passcode() -> str | None:
    env = os.environ.get("VPI_REMOTE_PASSCODE")
    if env:
        return env.strip()
    try:
        return passcode_file().read_text().strip() or None
    except OSError:
        return None


def shared_settings_arg(value: str | None) -> Path | Literal["auto"] | None:
    """--shared-settings / $VPI_SHARED_SETTINGS: a folder, "off", or unset = "auto" (beside the
    Hot Folder in Dropbox, so every computer finds the same one)."""
    if value is None or value.strip() == "" or value == "auto":
        return "auto"
    if value.strip().lower() == "off":
        return None
    return Path(value)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="vpi-serve", description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8020)
    ap.add_argument(
        "--backend",
        choices=["none", "simulated", "machinemotion"],
        default="none",
        help="none = boot idle and connect via the UI (default)",
    )
    ap.add_argument("--ip", default=None, help="controller IP (implies --backend machinemotion)")
    ap.add_argument(
        "--heater-io",
        default="1,0",
        help="IO module id,pin for the heater relay (UNVERIFIED default; confirm in commissioning)",
    )
    ap.add_argument("--poll-interval", type=float, default=0.2)
    ap.add_argument(
        "--print-min-wait",
        type=float,
        default=0.25,
        help="fallback floor (s) per wait step during a run. A wait after a real move now ends as "
        "soon as the move finishes (move-started detection), so this only bites no-op moves and is "
        "the safety margin against a stale 'complete'. Raise it if fast moves collide on hardware.",
    )
    ap.add_argument(
        "--print-poll-interval",
        type=float,
        default=0.1,
        help="finer telemetry cadence (s) while a run records, for smoother motion profiles / "
        "build-piston accuracy. Each poll makes several HTTP calls, so go below 0.1 only after "
        "checking the controller keeps up. Default 0.1 (10 Hz); equal to --poll-interval = off.",
    )
    ap.add_argument("--experiments-root", type=Path, default=None)
    ap.add_argument(
        "--jobs-root",
        type=Path,
        action="append",
        default=None,
        help="folder to scan for Meteor RIP jobs (job_info.json); repeatable. "
        "E.g. the MetPrint hot folder (its _archive is scanned too).",
    )
    ap.add_argument(
        "--site-origin",
        default="https://mattlmccoy.github.io",
        help="origin allowed to control this operator cross-origin; '' disables",
    )
    ap.add_argument(
        "--meteor-host",
        default=os.environ.get("VPI_METEOR_HOST") or None,
        help="Meteor Remote API host (MetPrint/MetIndustrial 'Accept TCP Commands'); 'localhost' "
        "on the controller PC. Enables spit, per-layer trigger/confirm. Default: $VPI_METEOR_HOST "
        "or off (hot-folder only).",
    )
    ap.add_argument("--meteor-port", type=int, default=5555, help="uplink port (default 5555)")
    ap.add_argument("--meteor-downlink-port", type=int, default=5556)
    ap.add_argument(
        "--meteor-cfg",
        type=Path,
        default=None,
        help="Meteor PrintEngine .cfg for the waveform/voltage editor (default: the one in the "
        "registry that PrintEngine loads, or $VPI_METEOR_CFG)",
    )
    ap.add_argument(
        "--shared-settings",
        default=os.environ.get("VPI_SHARED_SETTINGS") or None,
        help="folder the operators on every computer share print settings, limits, calibrations "
        "and camera settings through (default: 'VPI shared settings' beside the Hot Folder; "
        "'off' to disable). Default: $VPI_SHARED_SETTINGS",
    )
    ap.add_argument(
        "--meteor-path-map",
        default=os.environ.get("VPI_METEOR_PATH_MAP") or None,
        metavar="SRC=DST",
        help="when Meteor runs on another PC: job files under SRC on this machine are DST there, "
        "e.g. '/Users/me/GaTech Dropbox=C:\\Users\\me\\GaTech Dropbox'. MetPrint opens the files "
        "itself, so print jobs need this. Default: $VPI_METEOR_PATH_MAP",
    )
    ap.add_argument(
        "--relay",
        type=Path,
        default=Path(os.environ["VPI_RELAY_LINK"]) if os.environ.get("VPI_RELAY_LINK") else None,
        metavar="LINK_FILE",
        help="relay mode: forward everything to the lab PC's remote access instead of running a "
        "printer here. LINK_FILE is the lab's 'VPI remote link.html' in the shared Dropbox "
        "folder. The passcode comes from $VPI_REMOTE_PASSCODE or the file saved by "
        "--save-passcode. Default: $VPI_RELAY_LINK",
    )
    ap.add_argument("--save-passcode", action="store_true",
                    help="ask for the lab PC's remote-access passcode and save it on this computer "
                    f"({passcode_file()}, readable only by you), then exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.save_passcode:
        save_passcode(getpass.getpass("Lab PC remote-access passcode: "))
        print(f"saved to {passcode_file()}")
        return 0
    if args.relay is not None:
        code = load_passcode()
        if not code:
            ap.error("no passcode for the lab PC: run `vpi-serve --save-passcode` first "
                     "(or set $VPI_REMOTE_PASSCODE)")
        logging.getLogger(__name__).info("relay mode: forwarding to the lab PC via %s", args.relay)
        relay = create_relay_app(LabLink(args.relay, code), site_origin=args.site_origin or None)
        uvicorn.run(relay, host=args.host, port=args.port, log_level="info")
        return 0
    backend = "machinemotion" if args.ip else args.backend
    dev, pin = (int(x) for x in args.heater_io.split(","))
    app = create_app(
        backend=backend,
        ip=args.ip,
        poll_interval_s=args.poll_interval,
        print_poll_interval_s=args.print_poll_interval,
        print_min_wait_s=args.print_min_wait,
        experiments_root=args.experiments_root,
        jobs_roots=args.jobs_root,
        site_origin=args.site_origin or None,
        heater_io=(dev, pin),
        meteor_host=args.meteor_host,
        meteor_port=args.meteor_port,
        meteor_downlink_port=args.meteor_downlink_port,
        meteor_cfg=args.meteor_cfg,
        port=args.port,
        meteor_path_map=args.meteor_path_map,
        shared_settings=shared_settings_arg(args.shared_settings),
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
