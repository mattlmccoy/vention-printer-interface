"""Even-lighting correction (flat field) learned from a photo of a blank surface.

tiles.json holds measured numbers, not photos (this repo is public): the 18x32 grid of median colors
of two real print stills, a blank first layer (over-bright, its left side flattened at 199) and a
printed layer with stray ink around the part."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from vention_printer_interface.api.app import create_app
from vention_printer_interface.control.print_controller import PrintState
from vention_printer_interface.vision.capture import store_uploaded
from vention_printer_interface.vision.flat_field import (
    apply_flat_field,
    build_flat_field,
    load_flat_field,
    save_flat_field,
    unevenness,
)

FIX = Path(__file__).parent / "fixtures/flat_field"


def _real(name: str) -> np.ndarray:
    tiles = np.array(json.loads((FIX / "tiles.json").read_text())[name], np.uint8)
    return cv2.resize(tiles, (960, 540), interpolation=cv2.INTER_NEAREST)


def _shading(h: int = 270, w: int = 480) -> np.ndarray:
    """Brighter on the left with a tint at the edges, like the real camera (B, G, R gains)."""
    x = np.linspace(-1, 1, w)[None, :] * np.ones((h, 1))
    lum = 1.0 - 0.18 * x
    return np.stack([lum * (1 + 0.05 * x**2), lum, lum * (1 + 0.04 * x**2)], axis=-1)


def _photo(level: float = 130.0, scene: np.ndarray | None = None) -> np.ndarray:
    s = _shading()
    img = s * level * (1.0 if scene is None else scene[..., None])
    noise = np.random.default_rng(1).normal(0, 1.5, img.shape)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


def test_a_different_photo_comes_out_even_and_untinted() -> None:
    ff = build_flat_field(_photo(130), "flat-t")
    other = _photo(100)
    fixed, skipped = apply_flat_field(other, ff)
    assert skipped is None
    assert unevenness(other) > 0.25
    assert unevenness(fixed) < 0.02
    edge, mid = fixed[:, :30].reshape(-1, 3).mean(0), fixed[:, 225:255].reshape(-1, 3).mean(0)
    assert np.allclose(edge / edge[1], mid / mid[1], atol=0.015)


def test_marks_that_are_not_in_the_blank_photo_are_kept() -> None:
    scene = np.ones((270, 480))
    scene[100:150, 60:110] = 0.6
    scene[100:150, 380:430] = 0.6
    fixed, _ = apply_flat_field(_photo(130, scene), build_flat_field(_photo(130), "flat-t"))
    g = fixed.mean(axis=2)
    left, right = g[110:140, 70:100].mean(), g[110:140, 390:420].mean()
    assert left == pytest.approx(right, rel=0.02)  # same ink reads the same left and right
    assert left / g[200:260].mean() == pytest.approx(0.6, abs=0.02)


def test_a_printed_layer_is_refused_so_stray_ink_is_never_erased() -> None:
    with pytest.raises(ValueError, match="blank"):
        build_flat_field(_real("printed_powder"), "flat-t")


def test_stray_specks_alone_are_refused() -> None:
    img = _photo(130)
    rng = np.random.default_rng(2)
    ys, xs = rng.integers(0, 270, 1500), rng.integers(0, 480, 1500)
    img[ys, xs] = 60
    with pytest.raises(ValueError, match="blank"):
        build_flat_field(img, "flat-t")


def test_the_real_over_bright_blank_photo_is_refused_and_a_dimmer_one_accepted() -> None:
    img = _real("blank_too_bright")
    with pytest.raises(ValueError, match="too bright"):
        build_flat_field(img, "flat-t")
    build_flat_field((img * 0.85).astype(np.uint8), "flat-t")
    with pytest.raises(ValueError, match="too dark"):
        build_flat_field((img * 0.15).astype(np.uint8), "flat-t")


def test_another_photo_size_is_not_corrected_and_says_why() -> None:
    ff = build_flat_field(_photo(), "flat-t")
    img = np.full((60, 80, 3), 100, np.uint8)
    out, why = apply_flat_field(img, ff)
    assert out is img
    assert why is not None and "80x60" in why and "480x270" in why


def test_save_and_load_round_trip_and_a_broken_file_is_none(tmp_path: Path) -> None:
    p = tmp_path / "ff.json"
    assert load_flat_field(p) is None
    ff = build_flat_field(_photo(), "flat-t")
    save_flat_field(p, ff)
    back = load_flat_field(p)
    assert back is not None and back.version == "flat-t" and back.image_size == (480, 270)
    assert np.allclose(back.gain, ff.gain, atol=1e-4)
    p.write_text("{oops")
    assert load_flat_field(p) is None


def test_the_photo_as_taken_is_never_changed(tmp_path: Path) -> None:
    ff = build_flat_field(_photo(), "flat-t")
    img = _photo(100)
    paths = store_uploaded(img, run_dir=tmp_path, layer=1, stage="post_jet", flat_field=ff)
    assert paths is not None
    assert np.array_equal(cv2.imread(paths["raw"]), img)
    assert unevenness(cv2.imread(paths["registered"])) < 0.02
    side = json.loads(Path(paths["sidecar"]).read_text())
    assert side["flat_field"] == {"version": "flat-t", "applied": True, "skipped_reason": None}


def test_without_a_correction_the_sidecar_says_none(tmp_path: Path) -> None:
    paths = store_uploaded(_photo(100), run_dir=tmp_path, layer=1, stage="post_jet")
    assert paths is not None
    assert json.loads(Path(paths["sidecar"]).read_text())["flat_field"] is None


def test_api_capture_check_use_and_remove(tmp_path: Path, monkeypatch: Any) -> None:
    def png(img: np.ndarray) -> bytes:
        ok, buf = cv2.imencode(".png", img)
        assert ok
        return buf.tobytes()

    app = create_app(backend="none", experiments_root=tmp_path, device_enumerator=lambda: [])
    url = "/api/vision/flat-field"
    with TestClient(app) as c:
        assert c.get(url).json() == {"flat_field": None}
        assert c.post(f"{url}/check", content=png(_photo())).status_code == 409
        r = c.post(url, content=png(_real("printed_powder")))
        assert r.status_code == 400 and "blank" in r.json()["detail"]
        assert c.post(url, content=b"nope").status_code == 400
        made = c.post(url, content=png(_photo())).json()["flat_field"]
        assert made["image_size"] == [480, 270] and made["unevenness"] > 0.25
        assert c.get(url).json()["flat_field"] == made
        chk = c.post(f"{url}/check", content=png(_photo(100))).json()
        assert chk["before"] > 0.25 and chk["after"] < 0.02
        run = c.post("/api/recording/start", json={"name": "ff"}).json()["run"]
        c.post("/api/vision/science/capture?layer=2&stage=post_jet", content=png(_photo(100)))
        side = json.loads((tmp_path / run / "vision/layer_0002/post_jet.json").read_text())
        assert side["flat_field"]["applied"] is True
        c.post("/api/recording/stop")
        monkeypatch.setattr(app.state.printer, "state", PrintState.RUNNING, raising=False)
        assert c.post(url, content=png(_photo())).status_code == 409
        assert c.delete(url).status_code == 409
        monkeypatch.undo()
        assert c.delete(url).json() == {"flat_field": None}
        assert c.get(url).json() == {"flat_field": None}


def test_measuring_a_photo_never_blocks_the_operator(tmp_path: Path, monkeypatch: Any) -> None:
    """Same freeze as the science save: a full-size photo takes over a second to measure."""
    import asyncio

    from vention_printer_interface.api import app as app_module

    on_loop: dict[str, bool] = {}

    def spy(name: str) -> None:
        real = getattr(app_module, name)

        def wrapped(*args: Any) -> Any:
            try:
                asyncio.get_running_loop()
                on_loop[name] = True
            except RuntimeError:
                on_loop[name] = False
            return real(*args)

        monkeypatch.setattr(app_module, name, wrapped)

    spy("build_flat_field")
    spy("apply_flat_field")
    ok, buf = cv2.imencode(".png", _photo())
    assert ok
    app = create_app(backend="none", experiments_root=tmp_path, device_enumerator=lambda: [])
    with TestClient(app) as c:
        assert c.post("/api/vision/flat-field", content=buf.tobytes()).status_code == 200
        assert c.post("/api/vision/flat-field/check", content=buf.tobytes()).status_code == 200
    assert on_loop == {"build_flat_field": False, "apply_flat_field": False}
