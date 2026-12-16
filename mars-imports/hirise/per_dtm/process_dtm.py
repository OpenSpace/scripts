"""Per-DTM task: one HiRISE DTM -> two COGs on the global grid plus a JSON sidecar.

For one equirectangular inventory row:
  1. download the DTM .IMG and the chosen ortho (.JP2 + detached .LBL) to scratch,
  2. open both through their PDS labels with the measured pixel convention (common.hirise),
     with the ortho in the DTM's SRS, and compute bounds on the global grid, snapped
     outward to whole 512 px ortho tiles,
  3. warp the DEM: Float32 meters above the areoid, bilinear, nodata 0,
  4. warp the ortho to the same bounds at 4x: Byte, cubic, nodata 0, real zeros -> 1,
  5. write DEFLATE COGs and check the 4x size and bounds,
  6. cut both COGs into PNG tile packages on the global page grid (mrf/tiles.py), ready
     to append to the MRFs,
  7. write a sidecar: sources, label georeferencing, datum, stats, packages, offsets
     (measured later).

Runs wherever GDAL + numpy are installed (WSL locally, ghcr.io/osgeo/gdal on NRP):
  python3 per_dtm/process_dtm.py --dtm-id DTEEC_032206_1675_031850_1675_A01
  python3 per_dtm/process_dtm.py --index 17          # or JOB_COMPLETION_INDEX in the env

--index counts rows of the v1 job list (equirectangular rows with an ortho, see v1_rows).
Outputs go to <work>/cog/<dtm_id>/ and <work>/tiles/<dtm_id>/. Uploading to S3 is added
for the NRP pilot.
"""

import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # mars-imports/, for `common`
from common.crs import MARS_2000_SPHERE_WKT  # noqa: E402
from common.grid import DEM_GRID, ORTHO_GRID, TILE  # noqa: E402
from common.hirise import (DTM_VERTICAL_DATUM, PDS_CONFIG, configure_gdal,  # noqa: E402
                           expected_origin, gdal_source, label_for, same_projection)
sys.path.insert(0, str(HERE.parent / "mrf"))
import tiles  # noqa: E402

VERSION = "0.2"
USER_AGENT = f"mars-imports-hirise/{VERSION}"
DEFAULT_INVENTORY = HERE.parent / "data" / "inventory.csv"
DEFAULT_WORK = Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work" / "hirise"))
DTM_NODATA = -3.4028226550889045e38  # PDS MISSING_CONSTANT 16#FF7FFFFB#


# ---------------------------------------------------------------- inventory

def v1_rows(inventory: Path) -> list:
    """The v1 job list: equirectangular DTMs with a chosen ortho, in inventory order."""
    with open(inventory, newline="") as f:
        return [r for r in csv.DictReader(f)
                if r["projection"] == "EQUIRECTANGULAR" and r["chosen_ortho_url"]]


def find_row(inventory: Path, dtm_id: str = None, index: int = None) -> dict:
    rows = v1_rows(inventory)
    if dtm_id:
        for r in rows:
            if r["dtm_id"] == dtm_id:
                return r
        raise SystemExit(f"{dtm_id} is not in the v1 job list")
    return rows[index]


# ---------------------------------------------------------------- download

def download(url: str, path: Path, tries: int = 4) -> Path:
    if path.exists() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 22)
            tmp.replace(path)
            return path
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(30 * 2 ** attempt)


# ---------------------------------------------------------------- PDS labels

LABEL_KEYS = ("MAP_PROJECTION_TYPE", "A_AXIS_RADIUS", "CENTER_LATITUDE", "CENTER_LONGITUDE",
              "MAP_SCALE", "MAP_RESOLUTION", "LINE_PROJECTION_OFFSET", "SAMPLE_PROJECTION_OFFSET",
              "LINES", "LINE_SAMPLES", "MINIMUM_LATITUDE", "MAXIMUM_LATITUDE",
              "WESTERNMOST_LONGITUDE", "EASTERNMOST_LONGITUDE", "MISSING_CONSTANT",
              "VALID_MINIMUM", "VALID_MAXIMUM", "PRODUCT_ID", "PRODUCT_VERSION_ID")


def read_label(path: Path) -> dict:
    """Selected keywords from a PDS3 label (attached or detached); first occurrence wins."""
    with open(path, "rb") as f:
        text = f.read(200_000).decode("latin-1")
    text = text.split("\nEND\r", 1)[0].split("\nEND\n", 1)[0]
    out = {}
    for m in re.finditer(r"^\s*([A-Z_0-9:^]+)\s*=\s*(.+?)\s*$", text, re.M):
        k, v = m.group(1), m.group(2)
        if k in LABEL_KEYS and k not in out:
            v = re.sub(r"\s*<.*?>\s*$", "", v).strip().strip('"')
            out[k] = v
    return out


def verify_sources(dtm_src: str, dtm_lbl: dict, ortho_src: str, ortho_lbl: dict) -> dict:
    """Both open with the PDS driver at the origin the convention predicts (guards GDAL changes)."""
    out = {}
    for name, src, lbl in (("dtm", dtm_src, dtm_lbl), ("ortho", ortho_src, ortho_lbl)):
        ds = gdal.Open(src)
        if ds.GetDriver().ShortName != "PDS":
            raise RuntimeError(f"{src} opened with {ds.GetDriver().ShortName}, not PDS")
        gt = ds.GetGeoTransform()
        ex = expected_origin(lbl)
        if abs(gt[0] - ex[0]) > 1e-6 or abs(gt[3] - ex[1]) > 1e-6:
            raise RuntimeError(f"{name} origin {gt[0]:.4f},{gt[3]:.4f} != label {ex[0]:.4f},{ex[1]:.4f}; "
                               "is common.hirise.configure_gdal applied?")
        out[name] = [gt[0], gt[3]]
    return out


# ---------------------------------------------------------------- grid

def lonlat_bounds(src: str, srs: str = None) -> tuple:
    """(west, south, east, north) of a raster in Mars 2000 lon/lat, -180..180."""
    vrt = gdal.Warp("", src, format="VRT", srcSRS=srs, dstSRS=MARS_2000_SPHERE_WKT)
    gt, w, h = vrt.GetGeoTransform(), vrt.RasterXSize, vrt.RasterYSize
    return gt[0], gt[3] + h * gt[5], gt[0] + w * gt[1], gt[3]


def target_bounds(dtm_src: str, ortho_src: str, srs: str) -> tuple:
    """Union of DTM and ortho footprints, snapped outward to whole ortho tiles (512 px at level 17).

    A whole ortho tile is 128 DEM pixels, so the same bounds sit on the DEM grid too.
    """
    a, b = lonlat_bounds(dtm_src), lonlat_bounds(ortho_src, srs)
    w, s = min(a[0], b[0]), min(a[1], b[1])
    e, n = max(a[2], b[2]), max(a[3], b[3])
    if e - w > 10:
        raise RuntimeError(f"footprint spans {e - w:.1f} deg of longitude (antimeridian?)")
    return ORTHO_GRID.snap_bounds(w, s, e, n, multiple=TILE)


def grid_size(bounds: tuple, res: float) -> tuple:
    w, s, e, n = bounds
    return round((e - w) / res), round((n - s) / res)


# ---------------------------------------------------------------- warping

# Threads for every GDAL step. In a Kubernetes pod the CPU limit is a CFS quota, so the
# process still sees every core of the node: the Job must set HIRISE_THREADS to its CPU
# request (NRP flags pods whose use strays outside 20-200 % of the request).
THREADS = int(os.environ.get("HIRISE_THREADS") or len(os.sched_getaffinity(0)))
COG_OPTS = ["COMPRESS=DEFLATE", "BLOCKSIZE=512", "BIGTIFF=IF_SAFER", f"NUM_THREADS={THREADS}",
            "OVERVIEW_RESAMPLING=AVERAGE"]
TMP_OPTS = ["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=ZSTD", "BIGTIFF=YES",
            f"NUM_THREADS={THREADS}"]
WARP_OPTS = [f"NUM_THREADS={THREADS}", "INIT_DEST=0"]


def warp_dem(src: str, dst: Path, bounds: tuple) -> None:
    size = grid_size(bounds, DEM_GRID.res)
    tmp = dst.with_suffix(".tmp.tif")
    gdal.Warp(str(tmp), src, format="GTiff", dstSRS=MARS_2000_SPHERE_WKT, outputBounds=bounds,
              width=size[0], height=size[1], resampleAlg="bilinear", srcNodata=DTM_NODATA,
              dstNodata=0, outputType=gdal.GDT_Float32, multithread=True, warpMemoryLimit=1024,
              warpOptions=WARP_OPTS, creationOptions=TMP_OPTS)
    gdal.Translate(str(dst), str(tmp), format="COG", creationOptions=COG_OPTS + ["PREDICTOR=YES"])
    tmp.unlink()


def warp_ortho(src: str, dst: Path, bounds: tuple, srs: str) -> int:
    """Cubic warp with an alpha band, then nodata 0 outside and real zeros nudged to 1.

    Returns how many valid pixels were nudged from 0 to 1.
    """
    size = grid_size(bounds, ORTHO_GRID.res)
    tmp_a = dst.with_suffix(".alpha.tif")
    tmp_b = dst.with_suffix(".tmp.tif")
    gdal.Warp(str(tmp_a), src, format="GTiff", srcSRS=srs, dstSRS=MARS_2000_SPHERE_WKT,
              outputBounds=bounds, width=size[0], height=size[1], resampleAlg="cubic",
              srcNodata=0, dstAlpha=True,
              outputType=gdal.GDT_Byte, multithread=True, warpMemoryLimit=1024,
              warpOptions=WARP_OPTS, creationOptions=TMP_OPTS)
    a = gdal.Open(str(tmp_a))
    out = gdal.GetDriverByName("GTiff").Create(str(tmp_b), size[0], size[1], 1, gdal.GDT_Byte, TMP_OPTS)
    out.SetGeoTransform(a.GetGeoTransform())
    out.SetProjection(a.GetProjection())
    ob = out.GetRasterBand(1)
    ob.SetNoDataValue(0)
    nudged = 0
    for y in range(0, size[1], TILE):
        h = min(TILE, size[1] - y)
        v = a.GetRasterBand(1).ReadAsArray(0, y, size[0], h)
        m = a.GetRasterBand(2).ReadAsArray(0, y, size[0], h) > 0
        z = m & (v == 0)
        nudged += int(z.sum())
        v[z] = 1
        v[~m] = 0
        ob.WriteArray(v, 0, y)
    out = ob = a = None
    gdal.Translate(str(dst), str(tmp_b), format="COG", creationOptions=COG_OPTS + ["PREDICTOR=YES"])
    tmp_a.unlink()
    tmp_b.unlink()
    return nudged


# ---------------------------------------------------------------- checks / stats

def stats(path: Path) -> dict:
    ds = gdal.Open(str(path))
    b = ds.GetRasterBand(1)
    mn, mx, mean, sd = b.ComputeStatistics(False)
    valid = 0
    for y in range(0, ds.RasterYSize, 2048):
        a = b.ReadAsArray(0, y, ds.RasterXSize, min(2048, ds.RasterYSize - y))
        valid += int((a != 0).sum())
    gt = ds.GetGeoTransform()
    return {"width": ds.RasterXSize, "height": ds.RasterYSize, "geotransform": list(gt),
            "min": mn, "max": mx, "mean": mean, "std": sd, "valid_px": valid,
            "valid_fraction": valid / (ds.RasterXSize * ds.RasterYSize)}


def check(dem: dict, ortho: dict, row: dict) -> list:
    problems = []
    if (ortho["width"], ortho["height"]) != (4 * dem["width"], 4 * dem["height"]):
        problems.append("ortho is not exactly 4x the DEM size")
    gd, go = dem["geotransform"], ortho["geotransform"]
    if abs(gd[0] - go[0]) > 1e-9 or abs(gd[3] - go[3]) > 1e-9:
        problems.append("DEM and ortho origins differ")
    for gt, res in ((gd, DEM_GRID.res), (go, ORTHO_GRID.res)):
        if abs(gt[1] - res) > 1e-15 or abs(gt[5] + res) > 1e-15:
            problems.append(f"pixel size {gt[1]} is not the grid's {res}")
        if abs(((gt[0] + 180) / res) - round((gt[0] + 180) / res)) > 1e-6:
            problems.append("origin is off the global grid")
    if not (-9000 < dem["min"] < dem["max"] < 22000):
        problems.append(f"implausible elevation range {dem['min']:.0f}..{dem['max']:.0f}")
    if dem["valid_fraction"] < 0.2 or ortho["valid_fraction"] < 0.2:
        problems.append("less than 20% of the area has data")
    return problems


# ---------------------------------------------------------------- main task

def process(row: dict, work: Path, keep_raw: bool = True, force: bool = False) -> dict:
    dtm_id = row["dtm_id"]
    out_dir = work / "cog" / dtm_id
    dem_cog = out_dir / f"{dtm_id}_dem.tif"
    ortho_cog = out_dir / f"{dtm_id}_ortho.tif"
    sidecar = out_dir / f"{dtm_id}.json"
    packaged = all(tiles.package_paths(dtm_id, k, work)[1].exists() for k in ("dem", "ortho"))
    if not force and dem_cog.exists() and ortho_cog.exists() and sidecar.exists() and packaged:
        print(f"{dtm_id}: outputs exist, skipping", flush=True)
        return json.loads(sidecar.read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    raw = work / "raw" / dtm_id
    print(f"{dtm_id}: download", flush=True)
    dtm_url, ortho_url = row["dtm_url"], row["chosen_ortho_url"]
    dtm_path = download(dtm_url, raw / dtm_url.rsplit("/", 1)[1])
    ortho_path = download(ortho_url, raw / ortho_url.rsplit("/", 1)[1])
    download(label_for(ortho_url), Path(label_for(ortho_path)))
    dtm_src, ortho_src = gdal_source(dtm_path), gdal_source(ortho_path)  # ortho -> .LBL
    dtm_lbl, ortho_lbl = read_label(dtm_path), read_label(Path(ortho_src))
    origins = verify_sources(dtm_src, dtm_lbl, ortho_src, ortho_lbl)
    if not same_projection(dtm_lbl, ortho_lbl):
        raise RuntimeError("ortho and DTM labels describe different projections")
    dtm_srs = gdal.Open(dtm_src).GetProjection()  # the ortho's pixels live in this space
    td = time.time()

    bounds = target_bounds(dtm_src, ortho_src, dtm_srs)
    print(f"{dtm_id}: bounds {bounds}, DEM {grid_size(bounds, DEM_GRID.res)}, "
          f"ortho {grid_size(bounds, ORTHO_GRID.res)}", flush=True)
    print(f"{dtm_id}: dem warp", flush=True)
    warp_dem(dtm_src, dem_cog, bounds)
    t1 = time.time()
    print(f"{dtm_id}: ortho warp", flush=True)
    nudged = warp_ortho(ortho_src, ortho_cog, bounds, dtm_srs)
    t2 = time.time()
    print(f"{dtm_id}: stats", flush=True)
    dem_stats, ortho_stats = stats(dem_cog), stats(ortho_cog)
    problems = check(dem_stats, ortho_stats, row)
    side = {
        "dtm_id": dtm_id,
        "pipeline": {"stage": "hirise/per_dtm", "version": VERSION, "gdal": gdal.__version__},
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "crs": "Mars 2000 sphere (3396190 m), planetocentric lat, east lon -180..180",
        "grid": {"bounds_wsen": list(bounds), "tile": TILE,
                 "dem": {"name": DEM_GRID.name, "level": DEM_GRID.top_level, "res_deg": DEM_GRID.res},
                 "ortho": {"name": ORTHO_GRID.name, "level": ORTHO_GRID.top_level, "res_deg": ORTHO_GRID.res}},
        "dem": {"file": dem_cog.name, "dtype": "Float32", "units": "m", "nodata": 0,
                "vertical_datum": DTM_VERTICAL_DATUM, "resampling": "bilinear", **dem_stats},
        "ortho": {"file": ortho_cog.name, "dtype": "Byte", "nodata": 0, "resampling": "cubic",
                  "zeros_nudged_to_1": nudged, **ortho_stats},
        "sources": {
            "pixel_convention": "ulx = (0.5 - SAMPLE_PROJECTION_OFFSET) * MAP_SCALE, "
                                "uly = (LINE_PROJECTION_OFFSET - 0.5) * MAP_SCALE",
            "gdal_config": PDS_CONFIG,
            "dtm": {"url": dtm_url, "read_as": "PDS driver (attached label)", "label": dtm_lbl,
                    "origin_m": origins["dtm"]},
            "ortho": {"url": ortho_url, "label_url": label_for(ortho_url),
                      "read_as": "PDS driver via detached .LBL, in the DTM's SRS",
                      "srs_radius_used_km": dtm_lbl.get("A_AXIS_RADIUS"),
                      "obs": row["chosen_obs"], "kind": row["chosen_ortho_kind"], "label": ortho_lbl,
                      "origin_m": origins["ortho"]},
        },
        "inventory": {k: row[k] for k in ("map_scale_m", "proj_center_lat", "proj_center_lon",
                                           "min_lat", "max_lat", "min_lon", "max_lon", "dtm_date",
                                           "in_esri", "overlap_ids")},
        "offsets": {},  # filled by qa/measure_offsets.py; measured, never applied
        "problems": problems,
    }
    print(f"{dtm_id}: tile packages", flush=True)
    side["packages"] = {k: tiles.cut(cog, k, side, work) for k, cog in (("dem", dem_cog), ("ortho", ortho_cog))}
    t3 = time.time()
    side["timing_s"] = {"download": round(td - t0, 1), "dem_warp": round(t1 - td, 1),
                        "ortho_warp": round(t2 - t1, 1), "packages": round(t3 - t2, 1),
                        "total": round(t3 - t0, 1)}
    sidecar.write_text(json.dumps(side, indent=1))
    if not keep_raw:
        shutil.rmtree(raw, ignore_errors=True)
    print(f"{dtm_id}: done in {side['timing_s']['total']} s; problems: {problems or 'none'}", flush=True)
    return side


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    p.add_argument("--work", type=Path, default=DEFAULT_WORK)
    p.add_argument("--dtm-id", nargs="*")
    p.add_argument("--index", type=int, default=os.environ.get("JOB_COMPLETION_INDEX"))
    p.add_argument("--drop-raw", action="store_true", help="delete downloads when done")
    p.add_argument("--force", action="store_true")
    a = p.parse_args()
    gdal.SetConfigOption("GDAL_CACHEMAX", os.environ.get("GDAL_CACHEMAX", "1024"))
    gdal.SetConfigOption("OPJ_NUM_THREADS", str(THREADS))
    gdal.SetConfigOption("GDAL_NUM_THREADS", str(THREADS))
    configure_gdal(gdal)
    rows = ([find_row(a.inventory, dtm_id=d) for d in a.dtm_id] if a.dtm_id
            else [find_row(a.inventory, index=int(a.index))])
    failed = []
    for row in rows:
        try:
            side = process(row, a.work, keep_raw=not a.drop_raw, force=a.force)
            if side["problems"]:
                failed.append(row["dtm_id"])
        except Exception as e:
            print(f"{row['dtm_id']}: FAILED {e}", flush=True)
            failed.append(row["dtm_id"])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
