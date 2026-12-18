"""Waveform library preload (Matt 2026-12-17) and the waveform the one-press UNBLOCK uses.

The library is a private folder (``<shared settings>/waveforms``, synced by Dropbox, never this repo:
the waveforms are Xaar-confidential). Every ``.txt`` there (with its ``.plt`` palette, if any) is
copied into ``VPI waveforms`` beside Meteor's cfg and a free cfg slot points at it, once: a waveform
already in some slot (same bytes, or same waveform id) is skipped, and no existing slot is changed.
Meteor reads slots at start-up, so new ones need one MetPrint restart.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path
from typing import Any

from vention_printer_interface.meteor_remote.cfg import (
    MAX_WAVEFORM_SLOT,
    MeteorCfg,
    _resolve_wf,
    plan_edit,
)
from vention_printer_interface.meteor_remote.waveform import WaveformSpecs, parse_waveform_name

log = logging.getLogger(__name__)
VPI_WAVEFORM_DIR = "VPI waveforms"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def install_library(cfg: MeteorCfg, src: Path) -> dict[str, Any]:
    """Install every library waveform not already in a slot. Returns what was installed, skipped,
    and left out for lack of a free slot."""
    out: dict[str, Any] = {"installed": [], "skipped": [], "no_slot": [], "restart_required": False}
    if not src.is_dir():
        return out
    current = cfg.waveforms()
    have_sha, have_id = set(), set()
    for wf in current.values():
        parsed = parse_waveform_name(wf)
        if parsed:
            have_id.add(parsed["id"])
        p = _resolve_wf(cfg.path, wf)
        if p is not None:
            have_sha.add(_sha(p))
    free = [i for i in range(1, MAX_WAVEFORM_SLOT + 1) if i not in current]
    slots: dict[str, str] = {}
    dest_dir = cfg.path.parent / VPI_WAVEFORM_DIR
    for txt in sorted(src.glob("*.txt")):
        parsed = parse_waveform_name(txt.name)
        if _sha(txt) in have_sha or (parsed and parsed["id"] in have_id):
            out["skipped"].append(txt.name)
            continue
        if not free:
            out["no_slot"].append(txt.name)
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / txt.name
        shutil.copyfile(txt, dest)
        if txt.with_suffix(".plt").is_file():
            shutil.copyfile(txt.with_suffix(".plt"), dest.with_suffix(".plt"))
        slots[str(free.pop(0))] = str(dest)
        out["installed"].append(txt.name)
        have_sha.add(_sha(txt))
        if parsed:
            have_id.add(parsed["id"])
    if slots:
        out["backup"] = str(cfg.edit(plan_edit(cfg, {"waveform_slots": slots})))
        out["restart_required"] = True
        log.info("waveform library: installed %d into slots %s", len(slots), sorted(slots))
    return out


def unblock_slot(report: dict[str, Any], specs: WaveformSpecs) -> dict[str, Any] | None:
    """The slot one press of UNBLOCK uses: the waveform named ``unblock_waveform`` in the specs if it
    is installed, otherwise the first binary (2-level) library slot with a known limit."""
    slots = [s for s in report.get("slots", []) if s.get("found") and not s.get("printing")]
    named = str(specs.data.get("unblock_waveform") or "").upper()
    for s in slots:
        if named and s.get("id") == named:
            return dict(s)
    return next((s for s in slots if s.get("levels") == 2 and s.get("max_hz")), None)


SLOTS_EDITED = ".meteor_slots_edited"  # experiments root: when VPI last added cfg slots (epoch s)


def mark_slots_edited(root: Path, when: float) -> None:
    (root / SLOTS_EDITED).write_text(f"{when:.3f}")


def slots_edited_at(root: Path) -> float | None:
    try:
        return float((root / SLOTS_EDITED).read_text().strip())
    except (OSError, ValueError):
        return None


def restart_needed(edited_at: float | None, app_started_at: float | None) -> bool:
    """MetPrint reads cfg slots only at start-up: it must restart if VPI added slots after it
    started. (Not the cfg's mtime: Meteor rewrites its own cfg on every live voltage change.)"""
    return edited_at is not None and app_started_at is not None and edited_at > app_started_at
