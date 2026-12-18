"""Gate checks for assembled MRFs (and, with --url, for tiles served by AHTSE).

  python3 qa/check_mrf.py [--url http://localhost/Mars]  [dtm_id ...]

For each DTM:
  dem_roundtrip   MRF base level within tiles.DEM_MAX_ERROR of the COG wherever the COG has
                  data (LERC), after the near-0 m nudge; no data lost, and no COG nodata
                  decoding as ~0 m (nodata_near0_px: a LERC page written without its mask)
  ortho_roundtrip MRF base level == COG (PNG is lossless), nodata included, on edge blocks
  ortho_error     error on valid pixels (mean abs, 99th percentile); must be 0
  overviews       each overview level has data over the DTM
  served          (with --url) tiles fetched from AHTSE decode to the MRF's pixels, at the
                  top level and at a mid level, and match ESRI's tile z/y/x numbering
"""

import argparse
import io
import json
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from common.grid import DEM_GRID, ORTHO_GRID, TILE, level_res  # noqa: E402

sys.path.insert(0, str(HERE.parent / "mrf"))
from tiles import DEM_MAX_ERROR, dem_values  # noqa: E402

WORK = Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work" / "hirise"))
MRF = {"dem": WORK / "mrf/HiRISE_DEM/HiRISE_DEM.mrf", "ortho": WORK / "mrf/HiRISE_Ortho/HiRISE_Ortho.mrf"}
GRID = {"dem": DEM_GRID, "ortho": ORTHO_GRID}
ESRI = {"dem": "http://astro.arcgis.com/arcgis/rest/services/OnMars/HiRISE_DEM/raw/tile",
        "ortho": "http://astro.arcgis.com/arcgis/rest/services/OnMars/HiRISELS/base/MapServer/tile"}


def blocks_of(cog: str, res: float):
    ds = gdal.Open(cog)
    gt = ds.GetGeoTransform()
    ox, oy = round((gt[0] + 180) / res), round((90 - gt[3]) / res)
    return ds, ox, oy


def compare_base(dtm_id: str, kind: str, max_blocks: int = 400) -> dict:
    cog = str(WORK / "cog" / dtm_id / f"{dtm_id}_{kind}.tif")
    res = GRID[kind].res
    src, ox, oy = blocks_of(cog, res)
    m = gdal.Open(str(MRF[kind]))
    mb = m.GetRasterBand(1)
    w, h = src.RasterXSize, src.RasterYSize
    out = {"blocks": 0, "edge_blocks": 0, "data_lost_px": 0, "nodata_filled_px": 0,
           "nodata_near0_px": 0, "mismatch_px": 0, "abs_err": []}
    rng = np.random.default_rng(0)
    coords = [(bx, by) for by in range(h // TILE) for bx in range(w // TILE)]
    rng.shuffle(coords)
    for bx, by in coords[:max_blocks]:
        s = src.GetRasterBand(1).ReadAsArray(bx * TILE, by * TILE, TILE, TILE)
        t = mb.ReadAsArray(ox + bx * TILE, oy + by * TILE, TILE, TILE)
        v = s != 0
        if not v.any():
            continue
        out["blocks"] += 1
        out["edge_blocks"] += int(not v.all())
        out["data_lost_px"] += int((v & (t == 0)).sum())
        out["nodata_filled_px"] += int((~v & (t != 0)).sum())  # only meaningful if nothing else is there
        if kind == "dem":  # a lost LERC mask: nodata decodes as ~0 m (overlapping DTMs never do)
            out["nodata_near0_px"] += int((~v & (t != 0) & (np.abs(t) < 1.0)).sum())
        if kind == "dem":
            e = np.abs(t[v].astype(np.float64) - dem_values(s)[v])
            out["mismatch_px"] += int((e > DEM_MAX_ERROR + 1e-3).sum())  # Float32 spacing at ~8 km is ~0.5 mm
        else:
            e = np.abs(t[v].astype(int) - s[v].astype(int))
        out["abs_err"].append(e)
    if out["abs_err"]:
        e = np.concatenate(out["abs_err"])
        out["mean_abs_err"], out["p99_abs_err"] = float(e.mean()), float(np.percentile(e, 99))
        out["max_abs_err"] = float(e.max())
    out.pop("abs_err")
    return out


def overview_coverage(dtm_id: str, kind: str) -> list:
    cog = str(WORK / "cog" / dtm_id / f"{dtm_id}_{kind}.tif")
    res = GRID[kind].res
    src, ox, oy = blocks_of(cog, res)
    w, h = src.RasterXSize, src.RasterYSize
    mds = gdal.Open(str(MRF[kind]))  # keep the dataset alive while its band is used
    b = mds.GetRasterBand(1)
    out = []
    for i in range(b.GetOverviewCount()):
        o = b.GetOverview(i)
        f = 2 ** (i + 1)
        x0, y0 = ox // f, oy // f
        x1, y1 = -(-(ox + w) // f), -(-(oy + h) // f)
        a = o.ReadAsArray(x0, y0, max(1, x1 - x0), max(1, y1 - y0))
        out.append(round(float((a != 0).mean()), 3))
    return out


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "mars-imports-hirise-qa/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        return b"" if e.code in (404, 400) else (_ for _ in ()).throw(e)


def decode(data: bytes) -> np.ndarray:
    if not data:
        return None
    p = "/vsimem/tile"
    gdal.FileFromMemBuffer(p, data)
    try:
        if data.startswith(b"CntZImage"):
            # ESRI's raw DEM tiles are bare LERC1 blobs. GDAL opens them via the MRF driver
            # as Byte unless told otherwise (it warns the option is unsupported, yet honours it).
            gdal.PushErrorHandler("CPLQuietErrorHandler")
            try:
                ds = gdal.OpenEx(p, open_options=["DATATYPE=Float32"])
            finally:
                gdal.PopErrorHandler()
        else:
            ds = gdal.Open(p)
        return ds.GetRasterBand(1).ReadAsArray()
    finally:
        gdal.Unlink(p)


def served(dtm_id: str, kind: str, base_url: str) -> list:
    """Compare served tiles with the MRF and with ESRI's tiles at the same z/y/x."""
    side = json.loads((WORK / "cog" / dtm_id / f"{dtm_id}.json").read_text())
    w, s, e, n = side["grid"]["bounds_wsen"]
    lat, lon = (s + n) / 2, (w + e) / 2
    grid = GRID[kind]
    mds = gdal.Open(str(MRF[kind]))  # keep the dataset alive while its band is used
    b = mds.GetRasterBand(1)
    name = MRF[kind].stem
    out = []
    for z in (grid.top_level, grid.top_level - 4):
        _, row, col = grid.tile(lat, lon, z)
        ours = decode(fetch(f"{base_url}/{name}/tile/{z}/{row}/{col}"))
        k = grid.top_level - z  # 0 = base, k = overview k-1
        band = b if k == 0 else b.GetOverview(k - 1)
        direct = band.ReadAsArray(col * TILE, row * TILE, TILE, TILE)
        esri = decode(fetch(f"{ESRI[kind]}/{z}/{row}/{col}"))  # DEM: Float32 metres (LERC)
        rec = {"z": z, "row": row, "col": col, "served": ours is not None}
        if ours is not None:
            # A plain decoder (GDAL WMS in OpenSpace) must reproduce nodata exactly; served
            # tiles are the MRF's own page bytes, so they should equal it; count both anyway.
            ours = ours.astype(direct.dtype)
            rec["served_eq_mrf"] = bool(np.array_equal(ours, direct))
            rec["max_abs_diff"] = float(np.abs(ours.astype(float) - direct.astype(float)).max())
            rec["nodata_became_data"] = int(((direct == 0) & (ours != 0)).sum())
            rec["data_became_nodata"] = int(((direct != 0) & (ours == 0)).sum())
        if ours is not None and esri is not None:
            v = (ours != 0) & (esri != 0)
            rec["overlap_with_esri"] = round(float(v.mean()), 3)
            if v.any():
                d = ours[v].astype(float) - esri[v].astype(float)
                rec["median_diff_vs_esri"] = float(np.median(d))
                rec["ncc_vs_esri"] = round(float(np.corrcoef(ours[v], esri[v])[0, 1]), 3)
        out.append(rec)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dtm_id", nargs="*")
    p.add_argument("--url", help="base URL of the served planet, e.g. http://localhost/Mars")
    a = p.parse_args()
    ids = a.dtm_id or sorted(x.name for x in (WORK / "cog").iterdir() if x.is_dir())
    ok = True
    for dtm_id in ids:
        print(dtm_id)
        for kind in ("dem", "ortho"):
            r = compare_base(dtm_id, kind)
            ov = overview_coverage(dtm_id, kind)
            bad = (r["data_lost_px"] or r["mismatch_px"] or r["nodata_near0_px"] or min(ov) == 0
                   or (kind == "ortho" and r.get("max_abs_err")))
            ok &= not bad
            print(f"  {kind:5s} base {r}  overview data fraction {ov}  {'FAIL' if bad else 'ok'}")
            if a.url:
                for t in served(dtm_id, kind, a.url):
                    ok &= t.get("served", False) and not t.get("nodata_became_data") \
                        and not t.get("data_became_nodata") and t["served_eq_mrf"]
                    print(f"        served {t}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
