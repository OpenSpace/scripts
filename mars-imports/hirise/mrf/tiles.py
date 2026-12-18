"""MRF page codec and per-DTM tile packages.

A tile package is one layer of one DTM cut into 512 px pages on the global grid, encoded
exactly as they will sit in the MRF data file:

  <work>/tiles/<dtm_id>/<dtm_id>_<kind>.tiles        encoded pages, concatenated
  <work>/tiles/<dtm_id>/<dtm_id>_<kind>.tiles.json   {"dtm_id", "kind", "priority",
                                                      "tiles": [[row, col, offset, size], ...]}

Per-DTM jobs cut the packages (the encoding is the expensive part, so it runs in
parallel across pods); mrf/assemble.py appends their bytes to the MRF without re-encoding.
All-nodata pages are left out. Rows and columns are base-level page numbers.

  python3 mrf/tiles.py cut DTM_ID [...]    # cut packages from existing COGs

Page formats (both nodata 0):
  dem    Float32 meters, raw LERC2 blob (as GDAL's MRF driver writes with COMPRESS=LERC),
         max error DEM_MAX_ERROR. LERC keeps a validity mask, so nodata decodes as exactly
         0; a real height within NEAR_ZERO of 0 m could also decode to 0, so it is stored
         as +-NEAR_ZERO (the Float32 twin of the old Int16 "real 0 m -> 1 m" rule).
         GDAL versions disagree on how to get the mask written: 3.4 masks pixels equal to
         NoData 0 and ignores NaN; 3.13 ignores NoData 0 (every pixel "valid", nodata
         stored as ~0 m: walls at DTM edges) and masks NaN. encode() checks the valid
         count in the LERC2 header and falls back to NaN, so either version writes the
         same masked blob, and raises if neither does. decode() maps masked pixels to 0
         whatever the reading GDAL fills them with (0, NaN or -1e10).
         Chosen over 16-bit PNG for precision: PNG holds integers only, so the DEM was
         rounded to whole meters, while HiRISE DTMs are good to well under a meter.
  ortho  Byte, 8-bit grayscale PNG; real zeros were already nudged to 1 in the COG
"""

import argparse
import json
import os
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from common.grid import DEM_GRID, ORTHO_GRID, TILE  # noqa: E402

WORK = Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work" / "hirise"))
GRIDS = {"dem": DEM_GRID, "ortho": ORTHO_GRID}
DTYPES = {"dem": np.float32, "ortho": np.uint8}
THREADS = int(os.environ.get("HIRISE_THREADS") or len(os.sched_getaffinity(0)))
PNG_OPTS = ["ZLEVEL=6"]
DEM_MAX_ERROR = 0.1          # meters, LERC maxZError (GDAL MRF option LERC_PREC)
NEAR_ZERO = 2 * DEM_MAX_ERROR
LERC_OPTS = ["COMPRESS=LERC", f"BLOCKSIZE={TILE}", f"OPTIONS=LERC_PREC={DEM_MAX_ERROR}"]


# ---------------------------------------------------------------- codec

def _read_vsimem(path: str) -> bytes:
    f = gdal.VSIFOpenL(path, "rb")
    gdal.VSIFSeekL(f, 0, 2)
    n = gdal.VSIFTellL(f)
    gdal.VSIFSeekL(f, 0, 0)
    data = gdal.VSIFReadL(1, n, f)
    gdal.VSIFCloseL(f)
    return bytes(data)


def lerc_valid(blob: bytes) -> int:
    """numValidPixel from a LERC2 header (versions 2 and 3+, which adds a checksum)."""
    if blob[:6] != b"Lerc2 ":
        raise ValueError("not a LERC2 blob")
    version = int.from_bytes(blob[6:10], "little")
    at = 10 + (4 if version >= 3 else 0) + 8  # after the checksum, nRows and nCols
    return int.from_bytes(blob[at:at + 4], "little", signed=True)


def _encode_lerc(a: np.ndarray, ndv: float) -> bytes:
    # a one-page MRF in memory: its data file is exactly one raw LERC2 page
    base = f"/vsimem/enc_{uuid.uuid4().hex}"
    ds = gdal.GetDriverByName("MRF").Create(base + ".mrf", a.shape[1], a.shape[0], 1,
                                            gdal.GDT_Float32, LERC_OPTS)
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(ndv)
    b.WriteArray(a)
    ds = None
    try:
        return _read_vsimem(base + ".lrc")
    finally:
        for ext in (".mrf", ".lrc", ".idx", ".mrf.aux.xml"):
            if gdal.VSIStatL(base + ext) is not None:
                gdal.Unlink(base + ext)


def encode(a: np.ndarray, kind: str) -> bytes:
    """One 512 x 512 page -> LERC2 (dem) or PNG (ortho) bytes."""
    if kind == "dem":
        a = a.astype(np.float32)
        nodata = a == 0
        want = int(a.size - nodata.sum())
        blob = _encode_lerc(a, 0)              # GDAL 3.4: pixels equal to 0 are masked
        if lerc_valid(blob) != want:           # GDAL 3.13: only NaN is masked
            blob = _encode_lerc(np.where(nodata, np.float32(np.nan), a), float("nan"))
        if lerc_valid(blob) != want:
            raise RuntimeError(f"LERC mask not written: {lerc_valid(blob)} valid pixels, want {want} "
                               f"(GDAL {gdal.__version__})")
        return blob
    mem = gdal.GetDriverByName("MEM").Create("", a.shape[1], a.shape[0], 1, gdal.GDT_Byte)
    mem.GetRasterBand(1).WriteArray(a.astype(np.uint8))
    path = f"/vsimem/enc_{uuid.uuid4().hex}.png"
    gdal.GetDriverByName("PNG").CreateCopy(path, mem, options=PNG_OPTS)
    try:
        return _read_vsimem(path)
    finally:
        gdal.Unlink(path)


def decode(data: bytes, kind: str) -> np.ndarray:
    path = f"/vsimem/dec_{uuid.uuid4().hex}"  # GDAL recognises PNG and LERC2 by content
    gdal.FileFromMemBuffer(path, data)
    try:
        ds = gdal.Open(path)  # keep the dataset alive while its band is read
        a = ds.GetRasterBand(1).ReadAsArray()
        ds = None
    finally:
        gdal.Unlink(path)
    a = a.astype(DTYPES[kind], copy=False)
    if kind == "dem":  # masked pixels: 0, NaN or a -1e10 fill depending on the GDAL version
        bad = ~np.isfinite(a) | (np.abs(a) > 1e6)
        if bad.any():
            a = a.copy()
            a[bad] = 0
    return a


def dem_values(s: np.ndarray, valid: np.ndarray = None) -> np.ndarray:
    """Float meters -> Float32 page values: nodata 0, real heights within NEAR_ZERO of 0 m
    pushed out to +-NEAR_ZERO so they cannot decode as nodata. `valid` defaults to s != 0."""
    s = s.astype(np.float32)
    v = s != 0 if valid is None else valid
    near = v & (np.abs(s) < NEAR_ZERO)
    s[near] = np.where(s[near] < 0, -NEAR_ZERO, NEAR_ZERO)
    s[~v] = 0
    return s


# ---------------------------------------------------------------- packages

def package_paths(dtm_id: str, kind: str, work: Path = WORK) -> tuple:
    base = work / "tiles" / dtm_id / f"{dtm_id}_{kind}.tiles"
    return base, base.with_name(base.name + ".json")


def priority(side: dict) -> list:
    """Merge priority, ascending: 2 m before 1 m, older release first, so later wins."""
    return [-round(float(side["inventory"]["map_scale_m"])), side["inventory"]["dtm_date"], side["dtm_id"]]


def cut(cog: Path, kind: str, side: dict, work: Path = WORK) -> dict:
    """Cut one COG into a tile package. Returns a summary for the sidecar."""
    res = GRIDS[kind].res
    ds = gdal.Open(str(cog))
    gt = ds.GetGeoTransform()
    ox, oy = round((gt[0] + 180.0) / res), round((90.0 - gt[3]) / res)
    w, h = ds.RasterXSize, ds.RasterYSize
    ds = None
    jobs = [(by, bx) for by in range(oy // TILE, (oy + h - 1) // TILE + 1)
            for bx in range(ox // TILE, (ox + w - 1) // TILE + 1)]
    local = threading.local()

    def page(job):
        by, bx = job
        if not hasattr(local, "band"):
            local.ds = gdal.Open(str(cog))
            local.band = local.ds.GetRasterBand(1)
        x0, y0 = max(bx * TILE, ox), max(by * TILE, oy)
        x1, y1 = min((bx + 1) * TILE, ox + w), min((by + 1) * TILE, oy + h)
        s = local.band.ReadAsArray(x0 - ox, y0 - oy, x1 - x0, y1 - y0)
        if not s.any():
            return None
        t = np.zeros((TILE, TILE), DTYPES[kind])
        t[y0 - by * TILE:y1 - by * TILE, x0 - bx * TILE:x1 - bx * TILE] = (
            dem_values(s) if kind == "dem" else s.astype(np.uint8))
        return encode(t, kind)

    data_path, index_path = package_paths(side["dtm_id"], kind, work)
    data_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = data_path.with_suffix(".part")
    tiles, offset = [], 0
    with open(tmp, "wb") as f, ThreadPoolExecutor(THREADS) as pool:
        for (by, bx), png in zip(jobs, pool.map(page, jobs, chunksize=16)):
            if png is None:
                continue
            f.write(png)
            tiles.append([by, bx, offset, len(png)])
            offset += len(png)
    tmp.replace(data_path)
    index = {"dtm_id": side["dtm_id"], "kind": kind, "grid": GRIDS[kind].name,
             "level": GRIDS[kind].top_level, "priority": priority(side), "tiles": tiles}
    index_path.write_text(json.dumps(index))
    return {"file": data_path.name, "tiles": len(tiles), "empty_skipped": len(jobs) - len(tiles),
            "bytes": offset}


def load_package(dtm_id: str, kind: str, work: Path = WORK) -> tuple:
    data_path, index_path = package_paths(dtm_id, kind, work)
    return data_path, json.loads(index_path.read_text())


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cut")
    c.add_argument("dtm_id", nargs="+")
    a = p.parse_args()
    for dtm_id in a.dtm_id:
        d = WORK / "cog" / dtm_id
        side = json.loads((d / f"{dtm_id}.json").read_text())
        for kind in GRIDS:
            s = cut(d / f"{dtm_id}_{kind}.tif", kind, side)
            print(f"{dtm_id} {kind}: {s['tiles']} pages, {s['empty_skipped']} empty, "
                  f"{s['bytes'] / 1e6:.1f} MB", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
