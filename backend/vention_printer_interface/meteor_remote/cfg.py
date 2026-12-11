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

import math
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
# Highest drive voltage any one ASIC may see. Xaar Aquinox User Manual (XA-068415-PU, tables 7-5
# and 7-8, section "High Voltage Power - VDD2"): VDD2(row, asic) = Vi + VOffset(row) +
# VPTrim(row, asic), and "at no time should the VDD2 voltage exceed" 29 V. In Meteor's cfg, Vi is
# [HeadDriverP:H] HeadVoltage, VOffset is [HeadP:H] HeadVoltageAdj (one per row) and VPTrim is
# [HeadP:H] VoltageTrim0..7 (one line per ASIC, one value per row).
VDD2_MAX = {"Xaar200X": 29.0}
_N_ASICS = 8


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
            v = _float(sec.get("HeadVoltage", default_v))
            out.append({
                "pcc": pcc, "hdc": hdc,
                "used": f"{pcc}:{hdc}" in planes,
                "waveform_idx": int(float(sec.get("WaveformFileIdx", default_wf))),
                "waveform_explicit": "WaveformFileIdx" in sec,
                "head_voltage": v,
                "drive": self.drive_check(pcc, hdc, v),
            })
        return sorted(out, key=lambda d: (d["pcc"], d["hdc"]))

    def _head_value(self, pcc: int, hdc: int, key: str) -> str | None:
        return (self.get(f"Head{pcc}:{hdc}", key) or self.get(f"Head{pcc}:{hdc}:1", key)
                or self.get("DefaultParameterValues", key))

    def row_offsets(self, pcc: int, hdc: int) -> list[dict[str, Any]]:
        """Per nozzle row, the voltage added on top of Vi: the row's VOffset (HeadVoltageAdj)
        and its highest ASIC PTrim (VoltageTrim0..7). One entry per row named in the cfg."""
        adj = _floats(self._head_value(pcc, hdc, "HeadVoltageAdj"))
        trims = [_floats(self._head_value(pcc, hdc, f"VoltageTrim{i}")) for i in range(_N_ASICS)]
        n_rows = max([len(adj), *(len(t) for t in trims)], default=0)
        rows = []
        for r in range(n_rows):
            off = adj[r] if r < len(adj) else (adj[0] if len(adj) == 1 else 0.0)
            row_trims = [t[r] for t in trims if r < len(t)]
            ptrim = max(row_trims, default=0.0)
            rows.append({"row": r + 1, "voffset": off, "ptrim": ptrim,
                         "total": round(off + ptrim, 4)})
        return rows

    def drive_check(self, pcc: int, hdc: int, vi: float | None,
                    offsets: list[float] | None = None) -> dict[str, Any]:
        """The highest per-ASIC drive voltage (VDD2) a head driver reaches at Vi, against the
        head type's limit. ``offsets`` replaces the cfg's per-row VOffsets (a live calibration
        edit sends its own); the ASIC trims always come from the cfg."""
        rows = self.row_offsets(pcc, hdc)
        if offsets is not None:
            by_row = {r["row"]: r for r in rows}
            rows = [{"row": i + 1, "voffset": o,
                     "ptrim": by_row.get(i + 1, {}).get("ptrim", 0.0),
                     "total": round(o + by_row.get(i + 1, {}).get("ptrim", 0.0), 4)}
                    for i, o in enumerate(offsets)]
        limit = VDD2_MAX.get(self.head_type)
        worst = max(rows, key=lambda r: r["total"], default=None)
        extra = worst["total"] if worst else 0.0
        max_vdd2 = round(vi + extra, 3) if vi is not None else None
        return {
            "limit_v": limit,
            "max_vdd2": max_vdd2,
            "row": worst["row"] if worst else None,
            "voffset": worst["voffset"] if worst else 0.0,
            "ptrim": worst["ptrim"] if worst else 0.0,
            # Highest Vi that keeps every ASIC at or under the limit, rounded down to 0.05 V.
            "max_head_voltage": (math.floor((limit - extra) * 20 + 1e-9) / 20
                                 if limit is not None else None),
            "over": bool(limit is not None and max_vdd2 is not None and max_vdd2 > limit + 1e-9),
        }

    def drive_warnings(self) -> list[str]:
        """One line per printing head driver whose saved Vi takes an ASIC past its limit."""
        drivers = self.head_drivers()
        used = [d for d in drivers if d["used"]] or drivers
        return [drive_message(d["pcc"], d["hdc"], d["head_voltage"], d["drive"])
                for d in used if d["drive"]["over"]]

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
            "drive_limit_v": VDD2_MAX.get(self.head_type),
            "drive_warnings": self.drive_warnings(),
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
                # Highest per-ASIC drive voltage (Vi + row offset + ASIC trim) and its limit.
                "max_drive_v": d["drive"]["max_vdd2"],
                "drive_limit_v": d["drive"]["limit_v"],
            })
        return {
            "cfg_path": str(self.path),
            "cfg_saved_at": datetime.fromtimestamp(self.path.stat().st_mtime)
            .isoformat(timespec="seconds"),
            "head_type": self.head_type,
            "tickle_freq_hz": _float(self.get("System", "TickleFreqHz")),
            "head_drivers": out,
            "drive_warnings": [drive_message(d["pcc"], d["hdc"], d["head_voltage"], d["drive"])
                               for d in used if d["drive"]["over"]],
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


def _floats(v: str | None) -> list[float]:
    """``"2.125,2,1.625"`` -> [2.125, 2.0, 1.625]; unreadable entries count as 0."""
    if not v:
        return []
    return [_float(x.strip()) or 0.0 for x in v.split(",")]


def drive_message(pcc: int, hdc: int, vi: float | None, drive: dict[str, Any]) -> str:
    """Why a head voltage is too high, in the operator's terms."""
    parts = f"row {drive['row']} offset {drive['voffset']:+g} V"
    if drive["ptrim"]:
        parts += f" + ASIC trim {drive['ptrim']:+g} V"
    return (f"HDC {pcc}:{hdc} at {vi:g} V drives row {drive['row']} at {drive['max_vdd2']:.2f} V "
            f"({parts}), over the printhead's {drive['limit_v']:g} V limit per ASIC. Use "
            f"{drive['max_head_voltage']:g} V or less.")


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
            drive = cfg.drive_check(pcc, hdc, v)
            if drive["over"]:
                raise CfgEditError(drive_message(pcc, hdc, v, drive))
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
