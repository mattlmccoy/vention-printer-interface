"""Printhead safety: mute the head (or row pairs) mid-print, and let E-STOP stop the heads too.

**Mute** uses Meteor's SIG_FORCEWHITE: the selected part of the head prints blank until it is
unmuted, even in the middle of a job. On the lab's HDC-2H2001 (Xaar 2001/2002) the signal's
``xaddr`` bits select row pairs: bit 0 = head 1 rows 1+2, bit 1 = head 1 rows 3+4, bit 2/3 = the
same for head 2; ``xaddr`` 0 = the whole driver board. Meteor does not report force-white state, so
this keeps what VPI set and the console shows it until cleared.

**E-STOP** (opt-in, ``estop_stops_head``): on the console's E-STOP the operator also, in order,
blanks every driver board, aborts the Meteor job (stop + delete) and powers the heads off. Each step
is best effort and independent, so one failing (e.g. the PCC not answering) never skips the others,
and the caller runs this beside the gantry stop so the gantry is never delayed.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)

PARTS = ("rows12", "rows34", "all")
WHOLE_BOARD = -1  # muted with xaddr 0 (E-STOP): the entire driver board


class SafetyClient(Protocol):
    def force_white(self, on: bool, pcc: int = 1, hdc: int = 1,
                    rows_mask: int = 0) -> dict[str, Any]: ...
    def head_power(self, on: bool, pcc: int = 1, hdc: int = 0) -> dict[str, Any]: ...


def part_bits(head: int, part: str) -> int:
    """FORCEWHITE xaddr bits for one head's part on an HDC-2H2001."""
    if part not in PARTS:
        raise ValueError(f"part must be one of {PARTS}")
    if not 1 <= head <= 4:
        raise ValueError("head must be 1..4")
    base = 2 * (head - 1)
    return {"rows12": 1 << base, "rows34": 2 << base, "all": 3 << base}[part]


def describe(mask: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(4):
        pair = (mask >> (2 * i)) & 0b11
        if pair:
            part = {1: "rows12", 2: "rows34", 3: "all"}[pair]
            out.append({"head": i + 1, "part": part})
    return out


@dataclass
class SafetySettings:
    estop_stops_head: bool = False

    @classmethod
    def load(cls, path: Path | None) -> SafetySettings:
        if path is None or not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text())
            return cls(**{k: raw[k] for k in cls.__dataclass_fields__ if k in raw})
        except (OSError, ValueError, TypeError) as exc:
            log.warning("ignoring unreadable %s: %s", path, exc)
            return cls()

    def save(self, path: Path | None) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2))
        tmp.replace(path)


class MeteorSafety:
    def __init__(
        self,
        client: SafetyClient,
        *,
        connect_fn: Callable[[], None],
        heads_fn: Callable[[], list[tuple[int, int, int]] | None],
        abort_fn: Callable[[], None],
        event_fn: Callable[[str, dict[str, Any] | None], None] | None = None,
        settings_path: Path | None = None,
    ) -> None:
        self.client = client
        self._connect_fn, self._heads_fn, self._abort_fn = connect_fn, heads_fn, abort_fn
        self._event_fn = event_fn or (lambda kind, data: None)
        self.settings_path = settings_path
        self.settings = SafetySettings.load(settings_path)
        self.muted: dict[tuple[int, int], int] = {}
        self.last_estop: dict[str, Any] | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------------------- settings
    def set_settings(self, estop_stops_head: bool) -> None:
        self.settings.estop_stops_head = bool(estop_stops_head)
        self.settings.save(self.settings_path)

    # ---------------------------------------------------------------------------------- mute
    def set_mute(self, pcc: int, hdc: int, head: int, part: str, on: bool) -> None:
        bits = part_bits(head, part)
        with self._lock:
            cur = self.muted.get((pcc, hdc), 0)
            if cur == WHOLE_BOARD:
                raise RuntimeError("E-STOP blanked this whole driver board: unmute all first")
            self._connect_fn()
            self.client.force_white(on, pcc, hdc, rows_mask=bits)
            new = (cur | bits) if on else (cur & ~bits)
            if new:
                self.muted[(pcc, hdc)] = new
            else:
                self.muted.pop((pcc, hdc), None)
        self._event_fn("meteor_mute", {"pcc": pcc, "hdc": hdc, "head": head, "part": part,
                                       "on": on})

    def unmute_all(self) -> None:
        with self._lock:
            self._connect_fn()
            for (pcc, hdc), mask in sorted(self.muted.items()):
                self.client.force_white(False, pcc, hdc,
                                        rows_mask=0 if mask == WHOLE_BOARD else mask)
                del self.muted[(pcc, hdc)]
        self._event_fn("meteor_unmute_all", None)

    # -------------------------------------------------------------------------------- e-stop
    def on_estop(self) -> dict[str, Any]:
        """Run on E-STOP (beside the gantry stop). Never raises."""
        if not self.settings.estop_stops_head:
            return {"skipped": True}
        heads = self._heads_fn() or [(1, 1, 1)]
        boards = sorted({(p, h) for p, h, _ in heads})
        pccs = sorted({p for p, _ in boards})
        steps: list[dict[str, Any]] = []

        def step(name: str, fn: Callable[[], None]) -> None:
            t0 = time.time()
            try:
                fn()
                steps.append({"step": name, "ok": True, "error": None,
                              "ms": round((time.time() - t0) * 1000)})
            except Exception as exc:  # noqa: BLE001 - every step runs regardless
                log.warning("E-STOP %s failed: %s", name, exc)
                steps.append({"step": name, "ok": False, "error": str(exc),
                              "ms": round((time.time() - t0) * 1000)})

        def blank() -> None:
            self._connect_fn()
            errors = []
            for pcc, hdc in boards:
                try:
                    self.client.force_white(True, pcc, hdc, rows_mask=0)
                    with self._lock:
                        self.muted[(pcc, hdc)] = WHOLE_BOARD
                except Exception as exc:  # noqa: BLE001 - try every board
                    errors.append(f"PCC{pcc}:HDC{hdc}: {exc}")
            if errors:
                raise RuntimeError("; ".join(errors))

        def power_off() -> None:
            for pcc in pccs:
                self.client.head_power(False, pcc, 0)

        step("blank heads", blank)
        step("abort Meteor job", self._abort_fn)
        step("head power off", power_off)
        res = {"t": time.time(), "steps": steps}
        self.last_estop = res
        self._event_fn("meteor_estop", res)
        return res

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            muted = [{"pcc": p, "hdc": h, "whole_board": m == WHOLE_BOARD,
                      "parts": [] if m == WHOLE_BOARD else describe(m)}
                     for (p, h), m in sorted(self.muted.items())]
        return {"estop_stops_head": self.settings.estop_stops_head, "muted": muted,
                "last_estop": self.last_estop}
