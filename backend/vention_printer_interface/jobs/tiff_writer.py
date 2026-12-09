"""Write Meteor-printable slice pages: N-bpp, WhiteIsZero TIFFs (the eLab Pro / meteor_rip format).

Same tags and layout as the lab's ``software/meteor/tools/meteor_rip.write_tiff`` (header, image
data, X/Y resolution rationals, then the IFD; WhiteIsZero, MSB fill order, chunky planar), written
uncompressed, which every TIFF reader (MetPrint included) accepts. Pixel values are ink levels:
0 = no ink, up to 2**bpp - 1.
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

_TYPE_SHORT, _TYPE_LONG, _TYPE_RATIONAL = 3, 4, 5


def _pack(levels: np.ndarray, bpp: int) -> bytes:
    per_byte = 8 // bpp
    h, w = levels.shape
    pad = (-w) % per_byte
    if pad:
        levels = np.pad(levels, ((0, 0), (0, pad)), constant_values=0)
    g = levels.reshape(h, -1, per_byte).astype(np.uint8)
    out = np.zeros(g.shape[:2], np.uint8)
    for i in range(per_byte):  # MSB first
        out |= (g[:, :, i] << (8 - bpp * (i + 1))).astype(np.uint8)
    return out.tobytes()


def write_levels_tiff(path: str | Path, levels: np.ndarray, *, bpp: int = 4,
                      dpi: int = 720) -> None:
    if bpp not in (1, 2, 4):
        raise ValueError("bpp must be 1, 2 or 4")
    if levels.ndim != 2:
        raise ValueError("levels must be a 2-D array")
    if levels.size and int(levels.max()) > (1 << bpp) - 1:
        raise ValueError(f"ink level {int(levels.max())} exceeds the {bpp}-bpp container")
    h, w = levels.shape
    data = _pack(levels, bpp)
    image_offset = 8
    xres = image_offset + len(data)
    yres = xres + 8
    ifd = yres + 8
    tags = sorted([
        (256, _TYPE_LONG, w), (257, _TYPE_LONG, h), (258, _TYPE_SHORT, bpp),
        (259, _TYPE_SHORT, 1),  # no compression
        (262, _TYPE_SHORT, 0),  # WhiteIsZero
        (266, _TYPE_SHORT, 1),  # FillOrder MSB
        (273, _TYPE_LONG, image_offset), (277, _TYPE_SHORT, 1), (278, _TYPE_LONG, h),
        (279, _TYPE_LONG, len(data)), (282, _TYPE_RATIONAL, xres), (283, _TYPE_RATIONAL, yres),
        (284, _TYPE_SHORT, 1),  # chunky
        (296, _TYPE_SHORT, 2),  # inches
    ])
    with open(path, "wb") as f:
        f.write(b"II" + struct.pack("<H", 42) + struct.pack("<I", ifd))
        f.write(data)
        f.write(struct.pack("<II", dpi, 1) + struct.pack("<II", dpi, 1))
        f.write(struct.pack("<H", len(tags)))
        for tag, typ, value in tags:
            f.write(struct.pack("<HHI", tag, typ, 1))
            short = typ == _TYPE_SHORT
            f.write(struct.pack("<HH", value, 0) if short else struct.pack("<I", value))
        f.write(struct.pack("<I", 0))
