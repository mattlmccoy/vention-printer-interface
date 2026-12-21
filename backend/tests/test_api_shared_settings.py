"""Shared settings wiring: the operator pushes saves to the shared folder and adopts other
computers' changes through the bounded loaders, never mid-print."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.print_controller import PrintState


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[TestClient, Path, Path]]:
    root, shared = tmp_path / "exp", tmp_path / "shared"
    root.mkdir()
    app = create_app(backend="none", experiments_root=root, poll_interval_s=0.05,
                     print_min_wait_s=0.1, print_step_timeout_s=5.0, shared_settings=shared)
    with TestClient(app) as c:
        yield c, root, shared


def test_a_saved_setting_reaches_the_shared_folder(env: tuple[TestClient, Path, Path]) -> None:
    c, _, shared = env
    plan = c.get("/api/print-settings").json()["plan"]
    plan["settle_s"] = 0.77
    assert c.put("/api/print-settings", json=plan).status_code == 200
    assert "print_settings" in c.post("/api/shared-settings/sync").json()["pushed"]
    assert json.loads((shared / ".print_settings.json").read_text())["settle_s"] == 0.77


def test_another_computers_limits_are_adopted(env: tuple[TestClient, Path, Path]) -> None:
    c, _, shared = env
    c.put("/api/safety-limits", json={"max_speed": {"4": 250}})
    c.post("/api/shared-settings/sync")
    data = json.loads((shared / ".limits.json").read_text())
    data["max_speed"]["4"] = 333.0  # edited on the other computer
    (shared / ".limits.json").write_text(json.dumps(data))
    assert "limits" in c.post("/api/shared-settings/sync").json()["pulled"]
    assert c.get("/api/safety-limits").json()["max_speed"]["4"] == 333.0


def test_adopted_print_settings_are_bounded(env: tuple[TestClient, Path, Path]) -> None:
    c, _, shared = env
    c.put("/api/print-settings", json=c.get("/api/print-settings").json()["plan"])
    c.post("/api/shared-settings/sync")
    data = json.loads((shared / ".print_settings.json").read_text())
    data["bed_layout"] = "sideways"  # nonsense from elsewhere must not get in
    data["settle_s"] = 0.33
    (shared / ".print_settings.json").write_text(json.dumps(data))
    c.post("/api/shared-settings/sync")
    plan = c.get("/api/print-settings").json()["plan"]
    assert plan["settle_s"] == 0.33 and plan["bed_layout"] == "standard"


def test_no_pull_while_printing(env: tuple[TestClient, Path, Path]) -> None:
    c, _, shared = env
    c.put("/api/print-settings", json=c.get("/api/print-settings").json()["plan"])
    c.post("/api/shared-settings/sync")
    data = json.loads((shared / ".print_settings.json").read_text())
    data["settle_s"] = 0.44
    (shared / ".print_settings.json").write_text(json.dumps(data))
    app = c.app
    app.state.printer.state = PrintState.RUNNING  # type: ignore[attr-defined]
    rep = c.post("/api/shared-settings/sync").json()
    assert rep["deferred"] == ["print_settings"]
    app.state.printer.state = PrintState.IDLE  # type: ignore[attr-defined]
    assert c.post("/api/shared-settings/sync").json()["pulled"] == ["print_settings"]
    assert c.get("/api/print-settings").json()["plan"]["settle_s"] == 0.44


def test_status_lists_the_folder_and_items(env: tuple[TestClient, Path, Path]) -> None:
    c, _, shared = env
    st = c.get("/api/shared-settings").json()
    assert st["enabled"] is True and st["folder"] == str(shared)
    assert "print_settings" in st["items"] and st["machine"]


def test_sharing_off_without_a_folder(tmp_path: Path) -> None:
    app = create_app(backend="none", experiments_root=tmp_path, poll_interval_s=0.05)
    with TestClient(app) as c:
        st = c.get("/api/shared-settings").json()
        assert st["enabled"] is False and st["items"] == {}


def test_server_flag_parsing() -> None:
    from vention_printer_interface.api.server import shared_settings_arg
    assert shared_settings_arg(None) == "auto"  # default: beside the Hot Folder
    assert shared_settings_arg("off") is None
    assert shared_settings_arg("/x/VPI shared settings") == Path("/x/VPI shared settings")


def test_camera_settings_live_on_the_operator(env: tuple[TestClient, Path, Path]) -> None:
    c, root, shared = env
    assert c.get("/api/camera-settings").json() == {}
    sci = {"resolution": "5120x3840", "frameRate": 5, "manual": {"exposureTime": 120}}
    assert c.put("/api/camera-settings", json={"science": sci}).status_code == 200
    assert c.get("/api/camera-settings").json() == {"science": sci}
    assert json.loads((root / ".camera_settings.json").read_text())["science"] == sci
    assert "camera_settings" in c.post("/api/shared-settings/sync").json()["pushed"]
    bad = c.put("/api/camera-settings", json={"science": {"resolution": 5}})
    assert bad.status_code == 422  # malformed settings never stored


def test_start_puts_back_the_selected_jobs_layer_count(tmp_path: Path) -> None:
    # C1: another computer selecting a different job syncs ITS layer count into this computer's
    # print settings. Starting must use this computer's selected job, not the synced count.
    from tests.test_jobs import make_job
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    job_dir = make_job(jobs, layers=4)
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
                     jobs_roots=[jobs], shared_settings=tmp_path / "shared")
    with TestClient(app) as c:
        assert c.post("/api/jobs/select", json={"path": str(job_dir)}).status_code == 200
        plan = c.get("/api/print-settings").json()["plan"]
        plan["printing"]["n_layers"] = 99  # pulled from the other computer
        c.put("/api/print-settings", json=plan)
        c.post("/api/print/start", json={})  # refused here (no printer) — after reconciling
        assert c.get("/api/print-settings").json()["plan"]["printing"]["n_layers"] == 4


def test_start_keeps_the_layer_height_the_operator_picked(tmp_path: Path) -> None:
    # Matt 2026-12-21: picked 0.2 mm on the Print page for a job sliced at 0.1 mm; it printed at
    # 0.1. START re-applied the job's patch (count AND on-grid slicer drop) over his choice. The
    # Print page promises the slicer height is informational: START restores only the COUNT.
    from tests.test_jobs import make_job
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    job_dir = make_job(jobs, layers=4)  # sliced at 0.1 mm
    app = create_app(backend="none", experiments_root=tmp_path / "exp", poll_interval_s=0.05,
                     jobs_roots=[jobs], shared_settings=tmp_path / "shared")
    with TestClient(app) as c:
        assert c.post("/api/jobs/select", json={"path": str(job_dir)}).status_code == 200
        plan = c.get("/api/print-settings").json()["plan"]
        assert plan["printing"]["layer_thickness_mm"] == 0.1  # selecting the job suggests 0.1
        c.put("/api/print-settings", json={"printing": {"layer_thickness_mm": 0.2}})
        c.post("/api/print/start", json={})  # refused here (no printer) — after reconciling
        printing = c.get("/api/print-settings").json()["plan"]["printing"]
        assert printing["layer_thickness_mm"] == 0.2
        assert printing["n_layers"] == 4
