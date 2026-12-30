"""In-memory event log (spec §6): the last N operator/machine events for the Print view.

Not a substitute for the run recorder (which is the durable record); sinks let the recorder and
the API both receive every event from one place.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from vention_printer_interface.meteor_remote.client import error_message

log = logging.getLogger(__name__)
Sink = Callable[[str, dict[str, Any]], None]


METEOR_ERROR = "meteor_health_error"


def add_event(
    rows: deque[dict[str, Any]] | list[dict[str, Any]], label: str, data: dict[str, Any]
) -> None:
    """Append an event to ``rows``. A Meteor error already there (same message, same action) adds
    to that row's ``count`` and ``last_seen_ns`` instead: Meteor repeated one TIFF failure 1.4
    million times in a night, a 618 MB events.json (2026-12-21)."""
    now = time.time_ns()
    if label == METEOR_ERROR:
        data = {"count": 1, **data, "last_seen_ns": now}
        for row in rows:
            old = row["data"]
            if (row["label"] == label and old["action"] == data["action"]
                    and error_message(old["text"]) == error_message(data["text"])):
                old["count"] += data["count"]
                old["last_seen_ns"] = now
                return
    rows.append({"host_timestamp_ns": now, "label": label, "data": data})


class EventLog:
    def __init__(self, capacity: int = 200) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._sinks: list[Sink] = []
        self._lock = threading.Lock()

    def add_sink(self, sink: Sink) -> None:
        self._sinks.append(sink)

    def append(self, label: str, data: dict[str, Any] | None = None) -> None:
        payload = dict(data or {})
        with self._lock:
            add_event(self._events, label, payload)
        for sink in list(self._sinks):
            try:
                sink(label, payload)
            except Exception as exc:  # noqa: BLE001 - a sink must never break the caller
                log.warning("event sink failed: %s", exc)

    def recent(self, n: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        return items[-n:]
