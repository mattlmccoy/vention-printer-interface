"""Paper mode (2026-12-10, Matt): printing on paper needs only the printhead gantry. The print moves
the PRINTHEAD and nothing else — no piston drop, recoater, feed, heater or recoater-mounted camera —
runs only the printing layers, and starts without a primed bed or a feed-powder check."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_api_feed_budget import PLAN, _telemetry
from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.print_settings import PRINTHEAD, PrintSettings, compile_print
from vention_printer_interface.control.safety import SafetyLimits

MOVING = {"home", "move_abs", "move_rel", "seat_part", "set_speed", "set_accel"}


def _plan(**kw: Any) -> PrintSettings:
    base = PrintSettings().to_dict()
    base.update({"paper_mode": True, "heater_enabled": True, "capture_recoater_mm": 400.0,
                 "pre_heater_drop_mm": 0.5, "n_jet_passes": 2, **kw})
    base["thin_precoat"] = {**base["thin_precoat"], "n_layers": 3}
    base["printing"] = {**base["printing"], "n_layers": 4}
    base["postcoat"] = {**base["postcoat"], "n_layers": 2}
    base["postcoat_enabled"] = True
    return PrintSettings.bounded(base, SafetyLimits())


def test_paper_mode_moves_only_the_printhead() -> None:
    steps = compile_print(_plan())
    axes = {s.axis for s in steps if s.kind in MOVING}
    assert axes == {PRINTHEAD}
    assert not [s for s in steps if s.kind == "heater"]
    assert not [s for s in steps if s.label.startswith("capture:")]


def test_paper_mode_runs_only_the_printing_layers_with_every_jet_pass() -> None:
    plan = _plan()
    steps = compile_print(plan)
    starts = [s for s in steps if s.kind == "mark" and s.label == "layer_start"]
    assert len(starts) == 4 and {s.phase for s in starts} == {"printing"}
    jets = [s for s in steps if s.kind == "move_abs" and s.axis == PRINTHEAD
            and s.value == plan.printhead_end_mm]
    assert len(jets) == 4 * 2


def test_paper_mode_keeps_the_meteor_steps_and_the_spit() -> None:
    steps = compile_print(_plan(meteor_control=True, spit_count=50, purge_mode="per_layer"))
    kinds = [s.kind for s in steps]
    assert kinds.count("meteor_arm") == 1 and kinds.count("meteor_end") == 1
    assert kinds.count("meteor_trigger") == 4 * 2 and kinds.count("meteor_confirm") == 4 * 2
    assert kinds.count("meteor_spit") == 4


def test_paper_mode_is_off_by_default_and_round_trips() -> None:
    assert PrintSettings().paper_mode is False
    assert PrintSettings.from_dict(_plan().to_dict()).paper_mode is True


# ------------------------------------------------------------------------------- start the print
@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05,
                     print_min_wait_s=0.1, print_step_timeout_s=5.0)
    with TestClient(app) as c:
        yield c


def _connect_arm(c: TestClient) -> None:
    assert c.post("/api/connect", json={"backend": "simulated"}).status_code == 200
    for _ in range(100):
        if _telemetry(c):
            break
        time.sleep(0.02)
    assert c.post("/api/arm").status_code == 200


def test_paper_mode_starts_without_a_primed_bed_or_a_feed_check(client: TestClient) -> None:
    _connect_arm(client)
    assert client.put("/api/print-settings", json={**PLAN, "paper_mode": True}).status_code == 200
    r = client.post("/api/print/start", json={})
    assert r.status_code == 200, r.text


def test_a_powder_print_still_needs_a_primed_bed(client: TestClient) -> None:
    _connect_arm(client)
    assert client.put("/api/print-settings", json={**PLAN, "paper_mode": False}).status_code == 200
    r = client.post("/api/print/start", json={})
    assert r.status_code == 409 and "prime" in r.json()["detail"].lower()


def test_a_paper_print_leaves_the_primed_bed_unused(client: TestClient) -> None:
    from tests.test_api_feed_budget import _connect_arm_prime

    _connect_arm_prime(client)
    assert client.get("/api/primed").json()["status"]["state"] == "ready"
    assert client.put("/api/print-settings", json={**PLAN, "paper_mode": True}).status_code == 200
    assert client.post("/api/print/start", json={}).status_code == 200
    client.post("/api/print/abort")
    assert client.put("/api/print-settings", json={**PLAN, "paper_mode": False}).status_code == 200
    assert client.get("/api/primed").json()["status"]["state"] == "ready"


def test_a_paper_print_counts_only_its_printing_layers(client: TestClient) -> None:
    """Paper mode prints only the printing layers, so the layer counter (layer n of N) must not
    count precoats or postcoats it never runs."""
    _connect_arm(client)
    precoat = {**PLAN.get("thin_precoat", {}), "n_layers": 2}
    body = {**PLAN, "paper_mode": True, "thin_precoat": precoat}
    assert client.put("/api/print-settings", json=body).status_code == 200
    plan = PrintSettings.from_dict(client.get("/api/print-settings").json()["plan"])
    assert plan.total_layers > plan.printing.n_layers  # the bug needs precoat/postcoat layers
    assert client.post("/api/print/start", json={}).status_code == 200
    assert client.get("/api/status").json()["print"]["n_layers"] == plan.printing.n_layers
