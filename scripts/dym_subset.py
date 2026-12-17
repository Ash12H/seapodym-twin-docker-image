"""Cut a DYM file to a range of years, keeping every kept record byte for byte.

Usage: python3 -I dym_subset.py INPUT.dym OUTPUT.dym FIRST_YEAR LAST_YEAR

Used to prepare small test inputs (a few years of a projection). Only the time axis
(nlevel, t0, tfin, zlevel) and the data records change; the grid, the mask and the
min/max fields of the header are copied unchanged. Standard library only.
"""

import struct
import sys
from pathlib import Path

HEADER = struct.Struct("<4siffiiiff")  # magic, idfunc, min, max, nlon, nlat, nlevel, t0, tfin


def subset(src: Path, dst: Path, first_year: int, last_year: int) -> tuple[int, int]:
    """Write the records of ``src`` whose date falls in [first_year, last_year] to ``dst``."""
    buf = src.read_bytes()
    magic, idfunc, vmin, vmax, nlon, nlat, nlev, t0, tfin = HEADER.unpack_from(buf, 0)
    n2 = nlon * nlat
    off_xy = HEADER.size
    off_z = off_xy + 8 * n2
    off_mask = off_z + 4 * nlev
    off_data = off_mask + 4 * n2
    if len(buf) != off_data + 4 * n2 * nlev:
        raise ValueError(f"{src}: size does not match its header")
    zlev = struct.unpack_from(f"<{nlev}f", buf, off_z)
    keep = [i for i, z in enumerate(zlev) if first_year <= int(z) <= last_year]
    if not keep:
        raise ValueError(f"{src}: no record between {first_year} and {last_year}")
    if keep != list(range(keep[0], keep[-1] + 1)):
        raise ValueError(f"{src}: selected records are not contiguous")
    new_z = [zlev[i] for i in keep]
    new_t0 = new_z[0] if t0 == zlev[0] else t0
    new_tfin = new_z[-1] if tfin == zlev[-1] else tfin
    rec = 4 * n2
    out = bytearray()
    out += HEADER.pack(magic, idfunc, vmin, vmax, nlon, nlat, len(keep), new_t0, new_tfin)
    out += buf[off_xy:off_z]
    out += buf[off_z + 4 * keep[0] : off_z + 4 * (keep[-1] + 1)]
    out += buf[off_mask:off_data]
    out += buf[off_data + rec * keep[0] : off_data + rec * (keep[-1] + 1)]
    dst.write_bytes(bytes(out))
    return nlev, len(keep)


if __name__ == "__main__":
    a, b = subset(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
    print(f"{sys.argv[1]}: {a} -> {b} records")
