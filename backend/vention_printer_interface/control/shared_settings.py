"""Shared settings across computers (spec 2026-12-15-shared-settings-design.md).

Each item (print settings, priming, limits, calibrations, camera settings) is a set of files under
the operator's experiments root. A shared folder (in Dropbox, next to the Hot Folder) holds the same
files; Dropbox carries them between computers. ``SharedSync.sync`` reconciles the two by content
hash against the hash both sides had at the last sync (the "base", kept per machine):

* only local changed  -> push (copy local -> shared)
* only shared changed -> pull (copy shared -> local), but NOT while busy (print/macro running)
* both changed        -> the newer file wins; the loser is kept in the shared folder as
                         ``<file>.conflict-<machine>-<stamp>``
* never synced here   -> the shared copy wins (the folder is the source of truth once it exists);
                         an empty shared item is seeded from this machine.

Per-machine identity/state (camera roles, references, primed bed, Meteor host...) is never listed.
Files are only added/overwritten, never deleted; every write is atomic (temp + rename). A shared
JSON file that doesn't parse (Dropbox mid-transfer) is not pulled.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# item -> glob patterns relative to the experiments root (and to the shared folder)
ITEMS: dict[str, tuple[str, ...]] = {
    "print_settings": (".print_settings.json",),
    "priming": (".priming.json",),
    "limits": (".limits.json",),
    "camera_settings": (".camera_settings.json",),
    "vision_calibration": (".vision_calibration.json", ".vision_validation.json", ".autocal.json"),
    "calibrations": (".calibrations/*.json",),
    "vision_calibrations": ("vision_calibrations/cal-*/*",),
    # waveform clock periods (ids come from confidential Xaar docs: never in the repo)
    "waveform_specs": (".waveform_specs.json",),
}
# Machine state that lives beside shared files but must stay on this computer.
LOCAL_ONLY = frozenset({"ruler_pending.json"})
log = logging.getLogger(__name__)
STATE_FILE = ".shared_sync.json"  # per machine: base hashes
MANIFEST = "manifest.json"  # in the shared folder: who changed each item last


@dataclass
class SyncReport:
    pushed: list[str] = field(default_factory=list)
    pulled: list[str] = field(default_factory=list)
    deferred: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


def _ignored(name: str) -> bool:
    """Not a setting: our conflict backups, Dropbox conflicted copies, half-written temp files,
    and this computer's own machine state."""
    return (".conflict-" in name or "conflicted copy" in name or ".tmp-" in name
            or name.endswith(".tmp") or name in LOCAL_ONLY)


def _files(root: Path, patterns: tuple[str, ...]) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            if p.is_file() and not _ignored(p.name):
                out[p.relative_to(root).as_posix()] = p
    return out


def _hash(p: Path | None) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p is not None else ""


def _atomic_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp-{os.getpid()}")
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def _parses(files: dict[str, Path]) -> bool:
    for p in files.values():
        if p.suffix == ".json":
            try:
                json.loads(p.read_text())
            except (OSError, ValueError):
                return False
    return True


class SharedSync:
    def __init__(self, root: Path, shared: Path, machine: str) -> None:
        self.root, self.shared, self.machine = Path(root), Path(shared), machine
        self._waiting: set[str] = set()

    # ---- persistence ---------------------------------------------------------------------------
    def _load_base(self) -> dict[str, str]:
        try:
            data = json.loads((self.root / STATE_FILE).read_text())
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_base(self, base: dict[str, str]) -> None:
        tmp = self.root / f"{STATE_FILE}.tmp"
        tmp.write_text(json.dumps(base, indent=2, sort_keys=True))
        os.replace(tmp, self.root / STATE_FILE)

    def _manifest(self) -> dict[str, Any]:
        try:
            data = json.loads((self.shared / MANIFEST).read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _stamp(self, item: str) -> None:
        m = self._manifest()
        m[item] = {"machine": self.machine, "at": time.time()}
        tmp = self.shared / f".{MANIFEST}.tmp-{os.getpid()}"
        tmp.write_text(json.dumps(m, indent=2, sort_keys=True))
        os.replace(tmp, self.shared / MANIFEST)

    # ---- copying -------------------------------------------------------------------------------
    def _push(self, local: dict[str, Path]) -> None:
        for rel, p in local.items():
            _atomic_copy(p, self.shared / rel)

    def _pull(self, shared: dict[str, Path]) -> None:
        for rel, p in shared.items():
            _atomic_copy(p, self.root / rel)

    def _keep_loser(self, files: dict[str, Path], who: str) -> None:
        stamp = time.strftime("%Y%m%dT%H%M%S")
        for rel, p in files.items():
            _atomic_copy(p, self.shared / f"{rel}.conflict-{who}-{stamp}")

    # ---- the sync ------------------------------------------------------------------------------
    def sync(self, busy: bool) -> SyncReport:
        """Reconcile every item once, FILE BY FILE (a file only one side has is simply copied
        across). ``busy`` (a print or macro running/paused) defers pulls. A file that can't be
        copied (e.g. Windows/Dropbox holding it) is skipped and retried next tick; everything that
        did complete is still reported, and the base is saved after each item."""
        self.shared.mkdir(parents=True, exist_ok=True)
        base = self._load_base()
        rep = SyncReport()
        for item, patterns in ITEMS.items():
            local, shared = _files(self.root, patterns), _files(self.shared, patterns)
            did: set[str] = set()
            for rel in sorted(set(local) | set(shared)):
                try:
                    did |= self._sync_file(rel, local.get(rel), shared.get(rel), base, busy)
                except OSError as exc:
                    log.warning("shared settings: %s not synced this time (%s)", rel, exc)
            for kind, bucket in (("pushed", rep.pushed), ("pulled", rep.pulled),
                                 ("deferred", rep.deferred), ("conflict", rep.conflicts)):
                if kind in did:
                    bucket.append(item)
            if "pushed" in did:
                self._stamp(item)
            if "deferred" in did:
                self._waiting.add(item)
            elif "pulled" in did or not did:
                self._waiting.discard(item)
            self._save_base(base)
        return rep

    def _sync_file(self, rel: str, lp: Path | None, sp: Path | None, base: dict[str, str],
                   busy: bool) -> set[str]:
        lh, sh, b = _hash(lp), _hash(sp), base.get(rel)
        if lh == sh:
            base[rel] = lh
            return set()
        if sp is None or (lp is not None and b is not None and sh == b):
            assert lp is not None
            _atomic_copy(lp, self.shared / rel)  # new here, or changed only here
            base[rel] = lh
            return {"pushed"}
        if sp.suffix == ".json" and not _parses({rel: sp}):
            return set()  # Dropbox still writing it; try next tick
        local_changed = lp is not None and lh != b  # incl. never synced here (no base)
        ours_newer = lp is not None and lp.stat().st_mtime > sp.stat().st_mtime
        if local_changed and b is not None and lp is not None and ours_newer:
            self._keep_loser({rel: sp}, "other")  # both changed, ours is newer
            _atomic_copy(lp, self.shared / rel)
            base[rel] = lh
            return {"pushed", "conflict"}
        if busy:
            return {"deferred"}
        out = {"pulled"}
        if local_changed and lp is not None:  # both changed (theirs newer) or joining: keep ours
            self._keep_loser({rel: lp}, self.machine)
            out.add("conflict")
        _atomic_copy(sp, self.root / rel)
        base[rel] = sh
        return out

    def status(self) -> dict[str, dict[str, Any]]:
        """Per item: state ("in sync" | "waiting for the print to end" | "not set yet" |
        "changed here" | "changed on another computer"), and who/when last changed it."""
        base, man = self._load_base(), self._manifest()
        out: dict[str, dict[str, Any]] = {}
        for item, patterns in ITEMS.items():
            local, shared = _files(self.root, patterns), _files(self.shared, patterns)
            differ = [r for r in set(local) | set(shared)
                      if _hash(local.get(r)) != _hash(shared.get(r))]
            if not local and not shared:
                state = "not set yet"
            elif item in self._waiting:
                state = "waiting for the print to end"
            elif not differ:
                state = "in sync"
            elif any(_hash(local.get(r)) != base.get(r) for r in differ):
                state = "changed here"
            else:
                state = "changed on another computer"
            raw = man.get(item)
            entry: dict[str, Any] = raw if isinstance(raw, dict) else {}
            out[item] = {"state": state, "machine": entry.get("machine"), "at": entry.get("at")}
        return out
