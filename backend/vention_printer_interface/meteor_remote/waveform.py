"""Waveform inspector: what can be told about a Xaar waveform slot without decrypting it.

The waveform .txt is encrypted, but three things are readable:
- the ``.plt`` palette beside it (``Data = ...``: the head code sent for image grey levels 0..7);
  its highest code + 1 is the number of levels the waveform has;
- the file name, ``<ID>-Aquinox<6|12>-<n>LCB...``: waveform id, drop size (6 or 12 pL head), levels;
- nothing else: the waveform's clock period (SCLK) comes from Xaar's documents, so it is looked up
  in a small local registry (``.waveform_specs.json``, kept beside the operator's settings and
  synced through the shared folder, never in this repo, because the ids come from confidential
  Xaar documents). An unknown id shows "enter the clock period".

Xaar's formula for the highest firing frequency of a waveform:
    f_max [Hz] = 9e8 / (SCLK[ns] * 32 * 3 * (levels - 1))
Asking Meteor for more does not make the head fire faster; the head flags it as overclocking.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from vention_printer_interface.analysis.nozzle_usage import XAAR_2002_NOZZLES
from vention_printer_interface.meteor_remote.cfg import MeteorCfg, _resolve_wf, read_palette

log = logging.getLogger(__name__)

_NAME = re.compile(r"^(?P<id>[A-Za-z]{1,4}\d{1,4})-Aquinox(?P<gs>6|12)-(?P<lv>\d{1,2})L",
                   re.IGNORECASE)
SCLK_RANGE_NS = (50.0, 2000.0)
MAX_HZ_RANGE = (82.0, 100_000.0)  # Meteor's FPGA limits for spit/tickle


def max_frequency_hz(sclk_ns: float | None, levels: int | None) -> float | None:
    """Xaar's f_max for a waveform with this clock period and number of grey levels."""
    if not sclk_ns or not levels or levels < 2:
        return None
    return 9e8 / (float(sclk_ns) * 96.0 * (levels - 1))


def parse_waveform_name(path: str) -> dict[str, Any] | None:
    """``ZZ01-Aquinox6-2LCB-...`` -> {"id": "ZZ01", "drop_class": 6, "levels": 2}."""
    name = re.split(r"[\\/]", str(path))[-1]
    m = _NAME.match(name)
    if not m:
        return None
    return {"id": m.group("id").upper(), "drop_class": int(m.group("gs")),
            "levels": int(m.group("lv"))}


def overclock_message(freq_hz: float, max_hz: float | None) -> str | None:
    """The warning to show when ``freq_hz`` is above the waveform's limit (None = fine/unknown)."""
    if max_hz is None or freq_hz <= max_hz:
        return None
    return (f"overclocked: {freq_hz / 1000:g} kHz is above this waveform's "
            f"{max_hz / 1000:.2f} kHz limit — the head can't fire this fast. Each fire plays the "
            "whole waveform, and at this rate the next fire arrives before the last one has "
            "finished. The head flags that as overclocking, and Xaar doesn't say what it does "
            "with the extra fires: it may skip them, so you can get FEWER drops (and less "
            f"nozzle clearing), not more. Use {max_hz / 1000:.2f} kHz or less, or a waveform "
            "with fewer grey levels, which can fire faster")


def ink_ml(fires: int, *, levels: int | None, drop_pl: float = 6.0,
           nozzles: int = XAAR_2002_NOZZLES) -> tuple[float, float]:
    """(low, high) ink volume in mL for ``fires`` on every nozzle. A binary waveform fires one
    sub-drop per fire; an n-level one fires 1..n-1 (which level a spit uses is undocumented)."""
    per_ml = fires * nozzles * drop_pl * 1e-9
    top = max(1, (levels or 2) - 1)
    return round(per_ml, 4), round(per_ml * top, 4)


class WaveformSpecs:
    """The local registry:
    ``{"head_drop_class": 6, "waveforms": {ID: {sclk_ns | max_hz, source}}}``."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    @classmethod
    def load(cls, path: Path) -> WaveformSpecs:
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            return cls({})
        except (OSError, ValueError) as exc:
            log.warning("waveform specs %s unreadable: %s", path, exc)
            return cls({})
        return cls(data if isinstance(data, dict) else {})

    def save(self, path: Path) -> None:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True))
        tmp.replace(path)

    @property
    def head_drop_class(self) -> int | None:
        v = self.data.get("head_drop_class")
        return int(v) if v in (6, 12) else None

    def entry(self, wid: str) -> dict[str, Any] | None:
        e = (self.data.get("waveforms") or {}).get(wid.upper())
        return e if isinstance(e, dict) else None

    def set_waveform(self, wid: str, *, sclk_ns: float | None = None,
                     max_hz: float | None = None, source: str = "operator") -> None:
        if sclk_ns is None and max_hz is None:
            raise ValueError("give the clock period (ns) or the highest frequency (Hz)")
        if sclk_ns is not None and not SCLK_RANGE_NS[0] <= sclk_ns <= SCLK_RANGE_NS[1]:
            raise ValueError(f"clock period must be {SCLK_RANGE_NS[0]:g}..{SCLK_RANGE_NS[1]:g} ns")
        if max_hz is not None and not MAX_HZ_RANGE[0] <= max_hz <= MAX_HZ_RANGE[1]:
            raise ValueError(f"frequency must be {MAX_HZ_RANGE[0]:g}..{MAX_HZ_RANGE[1]:g} Hz")
        e: dict[str, Any] = {"source": source}
        if sclk_ns is not None:
            e["sclk_ns"] = sclk_ns
        if max_hz is not None:
            e["max_hz"] = max_hz
        self.data.setdefault("waveforms", {})[wid.upper()] = e


def inspect_waveform(path: Path | None, specs: WaveformSpecs) -> dict[str, Any]:
    """Everything the inspector shows for one waveform file."""
    name = re.split(r"[\\/]", str(path))[-1] if path is not None else ""
    found = path is not None and path.is_file()
    parsed = parse_waveform_name(name) or {}
    palette = read_palette(path) if found and path is not None else None
    pal_levels = max(palette) + 1 if palette else None
    levels = pal_levels or parsed.get("levels")
    wid = parsed.get("id")
    entry = specs.entry(wid) if wid else None
    sclk = (entry or {}).get("sclk_ns")
    max_hz = max_frequency_hz(sclk, levels) if sclk else (entry or {}).get("max_hz")
    warnings: list[str] = []
    if not found:
        warnings.append("waveform file not found")
    if pal_levels and parsed.get("levels") and pal_levels != parsed["levels"]:
        warnings.append(f"the name says {parsed['levels']} levels but the palette sends "
                        f"{pal_levels} — the palette is what the head gets")
    head = specs.head_drop_class
    if head and parsed.get("drop_class") and parsed["drop_class"] != head:
        warnings.append(f"made for a {parsed['drop_class']} pL head; this head is {head} pL "
                        "(the head flags a wrong-head waveform)")
    if found and max_hz is None:
        warnings.append("highest frequency unknown — enter this waveform's clock period (SCLK)")
    return {
        "name": name, "found": found, "id": wid, "drop_class": parsed.get("drop_class"),
        "levels": levels, "palette": palette, "sclk_ns": sclk,
        "sclk_source": (entry or {}).get("source"), "max_hz": max_hz,
        "subdrop_rate_hz": max_hz * (levels - 1) if max_hz and levels else None,
        "warnings": warnings,
    }


def slot_report(cfg: MeteorCfg, specs: WaveformSpecs) -> dict[str, Any]:
    """Every waveform slot in Meteor's cfg, inspected, plus which slot(s) the heads print with, the
    print waveform's limit, and the current base spit/tickle frequency against it."""
    drivers = cfg.head_drivers()
    used = [d for d in drivers if d["used"]] or drivers
    print_slots = sorted({int(d["waveform_idx"]) for d in used})
    slots = []
    for idx, wf in cfg.waveforms().items():
        resolved = _resolve_wf(cfg.path, wf)
        r = inspect_waveform(resolved or Path(wf), specs)
        slots.append({**r, "slot": idx, "printing": idx in print_slots})
    limits = [s["max_hz"] for s in slots if s["printing"]]
    print_max = min(limits) if limits and None not in limits else None
    base = cfg.summary().get("tickle_freq_hz")
    return {
        "slots": slots, "print_slots": print_slots, "print_max_hz": print_max,
        "head_drop_class": specs.head_drop_class, "base_freq_hz": base,
        "base_overclock": overclock_message(float(base), print_max) if base else None,
    }


def slot_limit_hz(report: dict[str, Any] | None, slot: int) -> float | None:
    """The highest frequency for spits on ``slot`` (0 = the print waveform); None = unknown."""
    if report is None:
        return None
    if slot == 0:
        return report["print_max_hz"]  # type: ignore[no-any-return]
    for s in report["slots"]:
        if s["slot"] == slot:
            return s["max_hz"]  # type: ignore[no-any-return]
    return None
