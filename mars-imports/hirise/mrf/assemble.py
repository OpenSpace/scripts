"""Assemble per-DTM COGs into the two global MRFs, then can the indexes for transfer.

  python3 mrf/assemble.py create                 # empty global MRFs (sparse .idx)
  python3 mrf/assemble.py insert [dtm_id ...]    # merge COGs in priority order, patch overviews
  python3 mrf/assemble.py can                    # canned indexes (.ix) for Globus / mod_mrf
  python3 mrf/assemble.py publish DEST           # copy data file + .ix (never the sparse .idx)

Two MRFs on the ESRI HiRISE Local Set grid (common.grid), 512 px pages, nodata 0:
  HiRISE_DEM    Int16 meters above the areoid, PNG pages (.ppg); real 0 m is stored as 1 m
  HiRISE_Ortho  Byte, PNG pages (.ppg); real 0 is already 1 in the COGs. JPEG was dropped:
              plain decoders (GDAL WMS) do not see the MRF zero mask, so edges fringe

Base level: merged per pixel. mrf_insert copies whole blocks, nodata included, so a DTM's
empty bounding-box corners would erase a neighbor; instead each touched block is read,
overwritten only where the new COG has data, and written back. "Last insert wins" holds
per pixel. Overviews: `mrf_insert -r Avg -start_level 1` over the COG's footprint, which
rebuilds only the touched overview tiles (nodata-aware averaging in GDAL's MRF driver).

Insert order: 2 m DTMs first, then 1 m, older DTM release before newer, so the finest,
newest data ends on top. Both MRFs use the same order.

The MRFs must live on a file system with sparse files (ext4 on NRP or in WSL, never
/mnt/c or S3): the ortho .idx is ~290 GB nominal, nearly all holes.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from common.crs import MARS_2000_SPHERE_WKT  # noqa: E402
from common.grid import DEM_GRID, ORTHO_GRID, TILE  # noqa: E402

WORK = Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work" / "hirise"))
MRF_DIR = WORK / "mrf"
BIN = Path(os.environ.get("MRF_BIN", Path.home() / "bin"))

LAYERS = {
    "dem": {"name": "HiRISE_DEM", "grid": DEM_GRID, "dtype": gdal.GDT_Int16, "ext": "ppg",
            "opts": ["COMPRESS=PNG"]},
    "ortho": {"name": "HiRISE_Ortho", "grid": ORTHO_GRID, "dtype": gdal.GDT_Byte, "ext": "ppg",
              "opts": ["COMPRESS=PNG"]},
}


def mrf_path(kind: str) -> Path:
    return MRF_DIR / LAYERS[kind]["name"] / f"{LAYERS[kind]['name']}.mrf"


def create(force: bool = False) -> None:
    for kind, L in LAYERS.items():
        p = mrf_path(kind)
        if p.exists() and not force:
            print(f"{p} exists")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        w, h = L["grid"].size
        opts = L["opts"] + [f"BLOCKSIZE={TILE}", "UNIFORM_SCALE=2",
                            f"DATANAME={p.with_suffix('.' + L['ext']).name}",
                            f"INDEXNAME={p.with_suffix('.idx').name}"]
        ds = gdal.GetDriverByName("MRF").Create(str(p), w, h, 1, L["dtype"], opts)
        ds.SetGeoTransform((-180.0, L["grid"].res, 0.0, 90.0, 0.0, -L["grid"].res))
        ds.SetProjection(MARS_2000_SPHERE_WKT)
        ds.GetRasterBand(1).SetNoDataValue(0)
        ds = None
        d = gdal.Open(str(p))
        b = d.GetRasterBand(1)
        idx = p.with_suffix(".idx")
        print(f"{p.name}: {d.RasterXSize} x {d.RasterYSize}, {b.GetOverviewCount()} overviews, "
              f"top {b.GetOverview(b.GetOverviewCount() - 1).XSize} x {b.GetOverview(b.GetOverviewCount() - 1).YSize}; "
              f"idx {idx.stat().st_size / 1e9:.1f} GB nominal, {idx.stat().st_blocks * 512 / 1e6:.1f} MB on disk")


# ---------------------------------------------------------------- insert

def insert_order(ids: list) -> list:
    """2 m before 1 m, then older release first: later inserts win."""
    def key(dtm_id):
        side = json.loads((WORK / "cog" / dtm_id / f"{dtm_id}.json").read_text())
        scale = float(side["inventory"]["map_scale_m"])
        return (-round(scale), side["inventory"]["dtm_date"], dtm_id)
    return sorted(ids, key=key)


def merge_base(cog: Path, kind: str) -> dict:
    """Per-pixel merge of one COG into the base level of the MRF. Returns block counts."""
    L = LAYERS[kind]
    res = L["grid"].res
    src = gdal.Open(str(cog))
    sb = src.GetRasterBand(1)
    gt = src.GetGeoTransform()
    # COG position on the global grid, in pixels
    ox, oy = round((gt[0] + 180.0) / res), round((90.0 - gt[3]) / res)
    w, h = src.RasterXSize, src.RasterYSize
    dst = gdal.Open(str(mrf_path(kind)), gdal.GA_Update)
    db = dst.GetRasterBand(1)
    np_type = np.int16 if kind == "dem" else np.uint8
    counts = {"written": 0, "skipped_empty": 0}
    for by in range(oy // TILE, (oy + h - 1) // TILE + 1):
        for bx in range(ox // TILE, (ox + w - 1) // TILE + 1):
            # intersection of this block with the COG, in global pixels
            x0, y0 = max(bx * TILE, ox), max(by * TILE, oy)
            x1, y1 = min((bx + 1) * TILE, ox + w), min((by + 1) * TILE, oy + h)
            s = sb.ReadAsArray(x0 - ox, y0 - oy, x1 - x0, y1 - y0)
            m = s != 0
            if not m.any():
                counts["skipped_empty"] += 1
                continue
            if kind == "dem":
                s = np.rint(s)
                s[m & (s == 0)] = 1  # a real 0 m would read as nodata
                s = np.clip(s, -32767, 32767).astype(np_type)
            else:
                s = s.astype(np_type)
            t = db.ReadAsArray(bx * TILE, by * TILE, TILE, TILE)
            sub = t[y0 - by * TILE:y1 - by * TILE, x0 - bx * TILE:x1 - bx * TILE]
            sub[m] = s[m]
            db.WriteArray(t, bx * TILE, by * TILE)
            counts["written"] += 1
    dst.FlushCache()
    dst = None
    return counts


def patch_overviews(cog: Path, kind: str) -> None:
    subprocess.run([str(BIN / "mrf_insert"), "-q", "-r", "Avg", "-start_level", "1",
                    str(cog), str(mrf_path(kind))], check=True)


def insert(ids: list) -> None:
    if not ids:
        ids = sorted(p.name for p in (WORK / "cog").iterdir() if p.is_dir())
    log = MRF_DIR / "inserted.jsonl"
    for dtm_id in insert_order(ids):
        for kind in LAYERS:
            cog = WORK / "cog" / dtm_id / f"{dtm_id}_{kind}.tif"
            c = merge_base(cog, kind)
            patch_overviews(cog, kind)
            print(f"{dtm_id} {kind}: {c['written']} base blocks written, {c['skipped_empty']} empty", flush=True)
            with open(log, "a") as f:
                f.write(json.dumps({"dtm_id": dtm_id, "layer": kind, **c}) + "\n")


# ---------------------------------------------------------------- can / publish

def can() -> None:
    for kind in LAYERS:
        idx = mrf_path(kind).with_suffix(".idx")
        ix = idx.with_suffix(".ix")
        subprocess.run([str(BIN / "can"), str(idx), str(ix)], check=True)
        print(f"{ix.name}: {ix.stat().st_size / 1e6:.2f} MB (idx {idx.stat().st_size / 1e9:.1f} GB nominal)")


def publish(dest: Path) -> None:
    """Copy what crosses Globus: the .mrf header, the data file and the canned .ix."""
    for kind, L in LAYERS.items():
        p = mrf_path(kind)
        d = dest / L["name"]
        d.mkdir(parents=True, exist_ok=True)
        for f in (p, p.with_suffix("." + L["ext"]), p.with_suffix(".ix")):
            shutil.copyfile(f, d / f.name)
        print(f"published {L['name']} to {d}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--force", action="store_true")
    i = sub.add_parser("insert")
    i.add_argument("dtm_id", nargs="*")
    sub.add_parser("can")
    pb = sub.add_parser("publish")
    pb.add_argument("dest", type=Path)
    a = p.parse_args()
    gdal.SetConfigOption("GDAL_CACHEMAX", "1024")
    if a.cmd == "create":
        create(a.force)
    elif a.cmd == "insert":
        insert(a.dtm_id)
    elif a.cmd == "can":
        can()
    else:
        publish(a.dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
