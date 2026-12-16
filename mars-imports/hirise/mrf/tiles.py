"""MRF page codec and per-DTM tile packages.

A tile package is one layer of one DTM cut into 512 px pages on the global grid, PNG
encoded exactly as they will sit in the MRF data file:

  <work>/tiles/<dtm_id>/<dtm_id>_<kind>.tiles        PNG pages, concatenated
  <work>/tiles/<dtm_id>/<dtm_id>_<kind>.tiles.json   {"dtm_id", "kind", "priority",
                                                      "tiles": [[row, col, offset, size], ...]}

Per-DTM jobs cut the packages (the PNG encoding is the expensive part, so it runs in
parallel across pods); mrf/assemble.py appends their bytes to the MRF without re-encoding.
All-nodata pages are left out. Rows and columns are base-level page numbers.

  python3 mrf/tiles.py cut DTM_ID [...]    # cut packages from existing COGs

Page formats (both nodata 0):
  dem    Int16 meters, stored as 16-bit grayscale PNG holding the Int16 bits (decoders that
         read UInt16 must reinterpret, as GDAL WMS with DataType Int16 does); rint, real
         0 m -> 1 m, clipped to +-32767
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
DTYPES = {"dem": np.int16, "ortho": np.uint8}
THREADS = int(os.environ.get("HIRISE_THREADS") or len(os.sched_getaffinity(0)))
PNG_OPTS = ["ZLEVEL=6"]


# ---------------------------------------------------------------- codec

def encode(a: np.ndarray, kind: str) -> bytes:
    """One 512 x 512 page -> PNG bytes."""
    if kind == "dem":
        a, gtype = a.astype(np.int16).view(np.uint16), gdal.GDT_UInt16
    else:
        a, gtype = a.astype(np.uint8), gdal.GDT_Byte
    mem = gdal.GetDriverByName("MEM").Create("", a.shape[1], a.shape[0], 1, gtype)
    mem.GetRasterBand(1).WriteArray(a)
    path = f"/vsimem/enc_{uuid.uuid4().hex}.png"
    gdal.GetDriverByName("PNG").CreateCopy(path, mem, options=PNG_OPTS)
    try:
        f = gdal.VSIFOpenL(path, "rb")
        gdal.VSIFSeekL(f, 0, 2)
        n = gdal.VSIFTellL(f)
        gdal.VSIFSeekL(f, 0, 0)
        data = gdal.VSIFReadL(1, n, f)
        gdal.VSIFCloseL(f)
    finally:
        gdal.Unlink(path)
    return bytes(data)


def decode(data: bytes, kind: str) -> np.ndarray:
    path = f"/vsimem/dec_{uuid.uuid4().hex}.png"
    gdal.FileFromMemBuffer(path, data)
    try:
        ds = gdal.Open(path)  # keep the dataset alive while its band is read
        a = ds.GetRasterBand(1).ReadAsArray()
        ds = None
    finally:
        gdal.Unlink(path)
    return a.view(np.int16) if kind == "dem" else a.astype(np.uint8, copy=False)


def dem_to_int16(s: np.ndarray) -> np.ndarray:
    """Float32 meters (nodata 0) -> Int16 page values (nodata 0, real 0 m -> 1 m)."""
    m = s != 0
    s = np.rint(s)
    s[m & (s == 0)] = 1
    return np.clip(s, -32767, 32767).astype(np.int16)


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
            dem_to_int16(s) if kind == "dem" else s.astype(np.uint8))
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
