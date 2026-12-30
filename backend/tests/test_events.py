from typing import Any

from vention_printer_interface.control.events import EventLog


def test_ring_keeps_last_n_and_orders_oldest_first() -> None:
    log = EventLog(capacity=3)
    for i in range(5):
        log.append(f"e{i}", {"i": i})
    recent = log.recent(10)
    assert [e["label"] for e in recent] == ["e2", "e3", "e4"]
    assert recent[0]["data"] == {"i": 2} and "host_timestamp_ns" in recent[0]
    assert [e["label"] for e in log.recent(1)] == ["e4"]


def test_listener_fanout_survives_exceptions() -> None:
    log = EventLog()
    seen: list[str] = []
    log.add_sink(lambda label, data: seen.append(label))
    log.add_sink(lambda label, data: 1 / 0)
    log.append("x", {})
    assert seen == ["x"]


def meteor_error(
    stamp: str, msg: str, count: int = 1, action: str = "logged only"
) -> dict[str, Any]:
    return {"text": f"[077b4] 22-12-2026 {stamp} {msg}", "action": action, "count": count}


def test_repeated_meteor_error_updates_its_row_and_keeps_distinct_ones() -> None:
    log = EventLog(capacity=5)
    log.append("print_started", {})
    for i in range(20):
        log.append("meteor_health_error", meteor_error(f"11:39:{i:02d}.000", "open failed", 3))
    log.append("meteor_health_error", meteor_error("11:40:00.000", "head fault"))
    log.append("meteor_health_error",
               meteor_error("11:40:01.000", "open failed", action="paused the print"))
    rows = log.recent(10)
    assert [(r["label"], r["data"].get("count")) for r in rows] == [
        ("print_started", None), ("meteor_health_error", 60), ("meteor_health_error", 1),
        ("meteor_health_error", 1)]
    repeated = rows[1]
    assert "11:39:00.000" in repeated["data"]["text"]  # the first line, to look up in Meteor's log
    assert repeated["data"]["last_seen_ns"] > repeated["host_timestamp_ns"]


def test_other_events_are_never_merged() -> None:
    log = EventLog()
    for _ in range(3):
        log.append("move", {"axis": 1})
    assert len(log.recent()) == 3
