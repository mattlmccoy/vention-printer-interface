"""Read and (narrowly) edit the Meteor PrintEngine configuration file.

The Remote API has no waveform command, so waveform selection is a config change: the active
``.cfg`` lists waveform slots in the head-type section (``[Xaar200X] Waveform21 = "...txt"``) and
each head driver picks one (``[HeadDriver1:1] WaveformFileIdx = 21``). PrintEngine reads the file
when MetPrint/MetIndustrial starts, so an edit needs an application restart to take effect.

Editing is deliberately narrow:
- only whitelisted keys (``EDITABLE``) with range checks;
- line-preserving: comments, alignment and every other line are left byte-for-byte alone;
- a timestamped backup (``<cfg>.vpi-YYYYmmdd-HHMMSS.bak``) is written before every change.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_SECTION = re.compile(r"^\s*\[([^\]]+)\]")
_KEYVAL = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(\"[^\"]*\"|[^;\r\n]*?)(\s*(;.*)?)$")
_HDC = re.compile(r"^HeadDriver(\d+):(\d+)$")
_WF = re.compile(r"^Waveform(\d+)$")

MAX_WAVEFORM_SLOT = 40
# Head-type voltage limits from the Meteor tech notes (KPEX_HeadVoltage valid range).
VOLTAGE_RANGE = {"Xaar200X": (15.0, 30.0)}
DEFAULT_VOLTAGE_RANGE = (0.0, 60.0)


def registry_cfg_path() -> Path | None:
    """The cfg PrintEngine is using (HKCU\\Software\\TTP\\Meteor\\PrintEngine\\Files)."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\TTP\Meteor\PrintEngine\Files") as k:
            value, _ = winreg.QueryValueEx(k, "ConfigFile")
    except OSError:
        return None
    return Path(str(value))


def resolve_cfg_path(explicit: Path | None = None) -> Path | None:
    p = explicit or (Path(os.environ["VPI_METEOR_CFG"]) if os.environ.get("VPI_METEOR_CFG")
                     else registry_cfg_path())
    return p if p is not None and p.is_file() else None


def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v


@dataclass
class MeteorCfg:
    path: Path
    sections: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> MeteorCfg:
        cfg = cls(path)
        cur = ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _SECTION.match(line)
            if m:
                cur = m.group(1).strip()
                cfg.sections.setdefault(cur, {})
                continue
            if line.lstrip().startswith(";"):
                continue
            kv = _KEYVAL.match(line)
            if kv and cur:
                cfg.sections[cur][kv.group(2)] = _unquote(kv.group(4))
        return cfg

    def get(self, section: str, key: str, default: str | None = None) -> str | None:
        return self.sections.get(section, {}).get(key, default)

    @property
    def head_type(self) -> str:
        return self.get("System", "HeadType") or ""

    def waveforms(self) -> dict[int, str]:
        sec = self.sections.get(self.head_type, {})
        out = {}
        for k, v in sec.items():
            m = _WF.match(k)
            if m:
                out[int(m.group(1))] = v
        return dict(sorted(out.items()))

    def head_drivers(self) -> list[dict[str, Any]]:
        """Configured HDCs with their effective waveform index and head voltage."""
        default_wf = self.get("DefaultParameterValues", "WaveformFileIdx") or "1"
        default_v = self.get("DefaultParameterValues", "HeadVoltage")
        planes = _plane_heads(self)
        out = []
        for name, sec in self.sections.items():
            m = _HDC.match(name)
            if not m:
                continue
            pcc, hdc = int(m.group(1)), int(m.group(2))
            out.append({
                "pcc": pcc, "hdc": hdc,
                "used": f"{pcc}:{hdc}" in planes,
                "waveform_idx": int(float(sec.get("WaveformFileIdx", default_wf))),
                "waveform_explicit": "WaveformFileIdx" in sec,
                "head_voltage": _float(sec.get("HeadVoltage", default_v)),
            })
        return sorted(out, key=lambda d: (d["pcc"], d["hdc"]))

    def summary(self) -> dict[str, Any]:
        vr = VOLTAGE_RANGE.get(self.head_type, DEFAULT_VOLTAGE_RANGE)
        return {
            "path": str(self.path),
            "modified": self.path.stat().st_mtime,
            "head_type": self.head_type,
            "pcc_type": self.get("System", "PccType"),
            "scanning": self.get("System", "Scanning"),
            "tickle_freq_hz": _float(self.get("System", "TickleFreqHz")),
            "tickle_enabled": self.get("System", "Tickle"),
            "xdpi": _float(self.get(self.head_type, "Xdpi")),
            "bits_per_pixel": _float(self.get(self.head_type, "BitsPerPixel")),
            "force_immediate_voltage_update": self.get(
                "Application", "ForceImmediateVoltageUpdate"),
            "auto_spit": {
                "active": self.get("Application", "IsAutoSpitSecondsActive"),
                "seconds": _float(self.get("Application", "AutoSpitSeconds")),
                "count": _float(self.get("Application", "AutoSpitCount")),
            },
            "plane_heads": sorted(_plane_heads(self)),
            "waveforms": [
                {"idx": i, "path": p, "name": Path(p).name, "exists": _wf_exists(self.path, p)}
                for i, p in self.waveforms().items()
            ],
            "head_drivers": self.head_drivers(),
            "voltage_range": list(vr),
        }

    def run_snapshot(self) -> dict[str, Any]:
        """What the heads were set to, as saved in this cfg: recorded with every print so paper
        and part tests can be compared by waveform, palette and drive voltage afterwards.

        Only head drivers that print (listed under [Planes]) are included, or all of them when
        the cfg names no planes. MetIndustrial's Setup window writes here when it saves, so a
        change still open in Setup isn't seen."""
        wfs = self.waveforms()
        default_adj = self.get("DefaultParameterValues", "HeadVoltageAdj")
        drivers = self.head_drivers()
        used = [d for d in drivers if d["used"]] or drivers
        out = []
        for d in used:
            wf = wfs.get(d["waveform_idx"])
            wf_path = _resolve_wf(self.path, wf) if wf else None
            adj_raw = (self.get(f"Head{d['pcc']}:{d['hdc']}", "HeadVoltageAdj")
                       or self.get(f"Head{d['pcc']}:{d['hdc']}:1", "HeadVoltageAdj")
                       or default_adj)
            adj = [_float(x.strip()) for x in adj_raw.split(",")] if adj_raw else []
            v = d["head_voltage"]
            out.append({
                "pcc": d["pcc"], "hdc": d["hdc"],
                "waveform_idx": d["waveform_idx"],
                "waveform": Path(wf.replace("\\", "/")).name if wf else None,
                "waveform_path": wf,
                "waveform_found": wf_path is not None,
                "palette": read_palette(wf_path) if wf_path else None,
                "head_voltage": v,
                "voltage_adj": adj,
                "channel_voltages": [round(v + a, 3) for a in adj if a is not None]
                if v is not None else [],
            })
        return {
            "cfg_path": str(self.path),
            "cfg_saved_at": datetime.fromtimestamp(self.path.stat().st_mtime)
            .isoformat(timespec="seconds"),
            "head_type": self.head_type,
            "tickle_freq_hz": _float(self.get("System", "TickleFreqHz")),
            "head_drivers": out,
        }

    # ------------------------------------------------------------------ editing
    def edit(self, changes: list[tuple[str, str, str]]) -> Path:
        """Apply (section, key, raw_value) edits in place; returns the backup path.
        Callers must validate first (see ``plan_edit``)."""
        lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        backup = self.path.with_name(f"{self.path.name}.vpi-{datetime.now():%Y%m%d-%H%M%S}.bak")
        shutil.copy2(self.path, backup)
        for section, key, value in changes:
            lines = _set(lines, section, key, value)
        self.path.write_text("".join(lines), encoding="utf-8")
        fresh = MeteorCfg.load(self.path)
        self.sections = fresh.sections
        return backup


def _float(v: str | None) -> float | None:
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


def _plane_heads(cfg: MeteorCfg) -> set[str]:
    """PCC:HDC entries referenced by [Planes] PlaneN = 1:1,1:2 ..."""
    out: set[str] = set()
    for k, v in cfg.sections.get("Planes", {}).items():
        if k.startswith("Plane"):
            out.update(x.strip() for x in v.split(",") if ":" in x)
    return out


def _resolve_wf(cfg_path: Path, wf: str) -> Path | None:
    """The waveform file a cfg entry points at, or None if it isn't there."""
    p = Path(wf)
    if p.is_absolute():
        return p if p.is_file() else None
    for r in (cfg_path.parent, Path(r"C:\Program Files\Meteor Inkjet\Meteor\Config")):
        if (r / p).is_file():
            return r / p
    return None


def read_palette(wf_path: Path) -> list[int] | None:
    """The grey-level palette (``Data = ...`` in the ``.plt`` beside a waveform): the head data
    sent for grey levels 0..7. None when there is no palette, so Meteor uses its default."""
    plt = wf_path.with_suffix(".plt")
    if not plt.is_file():
        return None
    for line in plt.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.split(";", 1)[0].strip()
        if s.lower().startswith("data") and "=" in s:
            try:
                return [int(x) for x in s.split("=", 1)[1].split(",")]
            except ValueError:
                return None
    return None


def _wf_exists(cfg_path: Path, wf: str) -> bool:
    p = Path(wf)
    if p.is_absolute():
        return p.is_file()
    # relative waveform paths resolve against the Meteor install's Config folder
    roots = [cfg_path.parent, Path(r"C:\Program Files\Meteor Inkjet\Meteor\Config")]
    return any((r / p).is_file() for r in roots)


def _set(lines: list[str], section: str, key: str, value: str) -> list[str]:
    """Set key=value inside [section]; replace the value in place (keeping alignment and the
    trailing comment), or append the key at the end of the section, or append the section."""
    start = end = None
    for i, line in enumerate(lines):
        m = _SECTION.match(line)
        if m:
            if start is not None:
                end = i
                break
            if m.group(1).strip() == section:
                start = i
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    if start is None:
        if lines and not lines[-1].endswith(("\n", "\r\n")):
            lines[-1] += eol
        return [*lines, f"[{section}]{eol}", f"{key:<25}= {value}{eol}"]
    end = len(lines) if end is None else end
    for i in range(start + 1, end):
        if lines[i].lstrip().startswith(";"):
            continue
        kv = _KEYVAL.match(lines[i].rstrip("\r\n"))
        if kv and kv.group(2) == key:
            nl = lines[i][len(lines[i].rstrip("\r\n")):]
            old = kv.group(4)
            pad = max(len(old) - len(value), 0) if kv.group(5) else 0
            lines[i] = f"{kv.group(1)}{key}{kv.group(3)}{value}{' ' * pad}{kv.group(5)}{nl}"
            return lines
    # insert before trailing blank lines of the section
    ins = end
    while ins > start + 1 and not lines[ins - 1].strip():
        ins -= 1
    return [*lines[:ins], f"{key:<25}= {value}{eol}", *lines[ins:]]


class CfgEditError(ValueError):
    pass


def plan_edit(cfg: MeteorCfg, body: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Validate a UI edit request into whitelisted (section, key, value) changes.

    body keys (all optional):
      head_drivers: [{pcc, hdc, waveform_idx?, head_voltage?}]
      waveform_slots: {idx: path}         (adds/replaces a [HeadType] WaveformN entry)
      tickle_freq_hz: int
      force_immediate_voltage_update: bool
    """
    changes: list[tuple[str, str, str]] = []
    ht = cfg.head_type
    if not ht:
        raise CfgEditError("cfg has no [System] HeadType")
    slots = dict(cfg.waveforms())
    for idx_raw, path in (body.get("waveform_slots") or {}).items():
        idx = int(idx_raw)
        if not 1 <= idx <= MAX_WAVEFORM_SLOT:
            raise CfgEditError(f"waveform slot {idx} outside 1..{MAX_WAVEFORM_SLOT}")
        path = str(path).strip()
        if not path.lower().endswith(".txt") or not _wf_exists(cfg.path, path):
            raise CfgEditError(f"waveform file not found (or not .txt): {path}")
        slots[idx] = path
        changes.append((ht, f"Waveform{idx}", f'"{path}"'))
    lo, hi = VOLTAGE_RANGE.get(ht, DEFAULT_VOLTAGE_RANGE)
    known = {(d["pcc"], d["hdc"]) for d in cfg.head_drivers()}
    for d in body.get("head_drivers") or []:
        pcc, hdc = int(d["pcc"]), int(d["hdc"])
        if (pcc, hdc) not in known:
            raise CfgEditError(f"no [HeadDriver{pcc}:{hdc}] section in the cfg")
        sec = f"HeadDriver{pcc}:{hdc}"
        if d.get("waveform_idx") is not None:
            wi = int(d["waveform_idx"])
            if wi not in slots:
                raise CfgEditError(f"waveform slot {wi} is not defined in [{ht}]")
            changes.append((sec, "WaveformFileIdx", str(wi)))
        if d.get("head_voltage") is not None:
            v = float(d["head_voltage"])
            if not lo <= v <= hi:
                raise CfgEditError(f"head voltage {v} V outside {lo}–{hi} V for {ht}")
            changes.append((sec, "HeadVoltage", f"{v:g}"))
    if body.get("tickle_freq_hz") is not None:
        f = int(body["tickle_freq_hz"])
        if not 82 <= f <= 100_000:
            raise CfgEditError("tickle/spit frequency must be 82..100000 Hz")
        changes.append(("System", "TickleFreqHz", str(f)))
    if body.get("force_immediate_voltage_update") is not None:
        changes.append(("Application", "ForceImmediateVoltageUpdate",
                        "1" if body["force_immediate_voltage_update"] else "0"))
    if not changes:
        raise CfgEditError("nothing to change")
    return changes
