"""Measure (never apply) placement offsets for per-DTM COGs.

For each DTM's COGs in <work>/cog/<dtm_id>/:
  esri_ortho  our ortho vs ESRI's HiRISE Local Set ortho (level 17, identical grid)
  esri_dem    our DEM vs ESRI's HiRISE DEM (level 15): horizontal shift and height difference
  dem_ortho   our DEM vs our own ortho: shading model (ortho ~ a*dz/dx + b*dz/dy) shift.
              This tests whether DEM and ortho line up with each other, with no ESRI involved.

Shifts are reported as the displacement (east_m, north_m) that would have to be applied to
OUR data to match the reference, estimated per window with FFT cross-correlation of
high-passed images and a parabolic sub-pixel peak. Results are written into each
sidecar's "offsets" and printed.

  python3 qa/measure_offsets.py [dtm_id ...]        # WSL: GDAL + numpy only
"""

import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from common.crs import MARS_2000_SPHERE_WKT, MARS_RADIUS_M  # noqa: E402
from common.grid import DEM_GRID, ORTHO_GRID, TILE  # noqa: E402

WORK = Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work" / "hirise"))

ESRI = {
    "ortho": ("http://astro.arcgis.com/arcgis/rest/services/OnMars/HiRISELS/base/MapServer/tile/${z}/${y}/${x}",
              ORTHO_GRID, "Byte"),
    "dem": ("http://astro.arcgis.com/arcgis/rest/services/OnMars/HiRISE_DEM/raw/tile/${z}/${y}/${x}",
            DEM_GRID, "Int16"),
}


def esri_wms(kind: str) -> str:
    url, grid, dtype = ESRI[kind]
    path = WORK / "qa" / f"esri_{kind}.wms"
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = grid.size
    path.write_text(f"""<GDAL_WMS>
  <Service name="TMS"><ServerUrl>{url}</ServerUrl></Service>
  <DataWindow><UpperLeftX>-180</UpperLeftX><UpperLeftY>90</UpperLeftY>
    <LowerRightX>180</LowerRightX><LowerRightY>-90</LowerRightY>
    <SizeX>{w}</SizeX><SizeY>{h}</SizeY><TileLevel>{grid.top_level}</TileLevel><YOrigin>top</YOrigin>
  </DataWindow>
  <Projection>{MARS_2000_SPHERE_WKT}</Projection>
  <BlockSizeX>512</BlockSizeX><BlockSizeY>512</BlockSizeY><BandsCount>1</BandsCount>
  <DataType>{dtype}</DataType>
  <MaxConnections>4</MaxConnections>
  <ZeroBlockHttpCodes>404,400</ZeroBlockHttpCodes>
  <Cache><Path>{WORK / 'qa' / 'wms_cache'}</Path></Cache>
</GDAL_WMS>""")
    return str(path)


# ---------------------------------------------------------------- image helpers

def box_blur(a: np.ndarray, k: int) -> np.ndarray:
    pad = k // 2
    c = np.pad(np.pad(a, pad, mode="edge").cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def highpass(a: np.ndarray, k: int) -> np.ndarray:
    return a - box_blur(a, k)


def xcorr_shift(ref: np.ndarray, mov: np.ndarray, max_shift: int) -> tuple:
    """(sx, sy, peak) with roll(mov, (sy, sx)) ~ ref; sub-pixel by parabola. Inputs fully valid."""
    h, w = ref.shape
    win = np.outer(np.hanning(h), np.hanning(w))
    a = (ref - ref.mean()) * win
    b = (mov - mov.mean()) * win
    c = np.fft.irfft2(np.fft.rfft2(a) * np.conj(np.fft.rfft2(b)), s=(h, w))
    c /= math.sqrt((a * a).sum() * (b * b).sum())
    c = np.fft.fftshift(c)
    cy, cx = h // 2, w // 2
    sub = c[cy - max_shift:cy + max_shift + 1, cx - max_shift:cx + max_shift + 1]
    iy, ix = np.unravel_index(np.argmax(sub), sub.shape)
    py, px = iy + cy - max_shift, ix + cx - max_shift

    def para(m, z, p):
        d = m - 2 * z + p
        return 0.0 if d == 0 else 0.5 * (m - p) / d

    fy = para(c[py - 1, px], c[py, px], c[py + 1, px])
    fx = para(c[py, px - 1], c[py, px], c[py, px + 1])
    edge = bool(abs(iy - max_shift) == max_shift or abs(ix - max_shift) == max_shift)
    return float(px - cx + fx), float(py - cy + fy), float(c[py, px]), edge


def read(path: str, gt0: tuple, x0: int, y0: int, n: int, res: float, dtype=np.float64) -> np.ndarray:
    """Read an n x n window at pixel (x0, y0) of a grid whose origin is gt0, from any raster on
    the same global grid (our COG or the ESRI WMS)."""
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    ox = round((gt0[0] - gt[0]) / res) + x0
    oy = round((gt[3] - gt0[1]) / res) + y0
    return ds.GetRasterBand(1).ReadAsArray(ox, oy, n, n).astype(dtype)


def pick_windows(path: str, n: int, count: int = 3, step: int = 16) -> list:
    """Top-left corners (full-res px) of up to `count` n x n windows that are fully valid,
    spread along the strip. Works on a mask decimated by `step`, eroded by one cell."""
    ds = gdal.Open(path)
    w, h = ds.RasterXSize // step, ds.RasterYSize // step
    m = ds.GetRasterBand(1).ReadAsArray(buf_xsize=w, buf_ysize=h,
                                        resample_alg=gdal.GRIORA_NearestNeighbour) != 0
    e = m.copy()
    e[1:] &= m[:-1]; e[:-1] &= m[1:]; e[:, 1:] &= m[:, :-1]; e[:, :-1] &= m[:, 1:]
    k = -(-n // step) + 1  # window size in mask cells, rounded up plus margin
    ii = np.pad(e.astype(np.int32).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    full = (ii[k:, k:] - ii[:-k, k:] - ii[k:, :-k] + ii[:-k, :-k]) == k * k
    ys, xs = np.nonzero(full)
    if len(ys) == 0:
        return []
    out = []
    for q in np.linspace(0.15, 0.85, count):
        target = ys.min() + q * (ys.max() - ys.min())
        i = np.argmin(np.abs(ys - target) + 1e-3 * np.abs(xs - np.median(xs)))
        out.append((int(xs[i]) * step, int(ys[i]) * step))
    return out


def summarize(shifts: list, res_x_m: float, res_y_m: float) -> dict:
    ok = [s for s in shifts if not s["edge"] and s["peak"] > 0.2]
    out = {"windows": shifts, "used": len(ok)}
    if ok:
        ex = [s["sx"] * res_x_m for s in ok]
        ny = [-s["sy"] * res_y_m for s in ok]
        out.update({"east_m": round(float(np.median(ex)), 3), "north_m": round(float(np.median(ny)), 3),
                    "east_m_spread": round(float(np.ptp(ex)), 3), "north_m_spread": round(float(np.ptp(ny)), 3)})
    return out


# ---------------------------------------------------------------- measurements

def measure_esri(cog: str, kind: str, lat: float, n: int, max_shift: int, hp: int) -> dict:
    grid = ORTHO_GRID if kind == "ortho" else DEM_GRID
    res = grid.res
    res_y_m = math.radians(res) * MARS_RADIUS_M
    res_x_m = res_y_m * math.cos(math.radians(lat))
    ds = gdal.Open(cog)
    gt = ds.GetGeoTransform()
    wms = esri_wms(kind)
    shifts = []
    heights = []
    for x0, y0 in pick_windows(cog, n, step=16 if kind == "ortho" else 4):
        ours = read(cog, (gt[0], gt[3]), x0, y0, n, res)
        ref = read(wms, (gt[0], gt[3]), x0, y0, n, res)
        valid = (ours != 0) & (ref != 0)
        frac = float(valid.mean())
        rec = {"x0": x0, "y0": y0, "valid": round(frac, 4)}
        if frac < 0.98:
            rec.update({"sx": None, "sy": None, "peak": 0.0, "edge": True, "note": "reference not covering"})
            shifts.append(rec)
            continue
        fill = lambda a: np.where(valid, a, a[valid].mean())
        sx, sy, peak, edge = xcorr_shift(highpass(fill(ref), hp), highpass(fill(ours), hp), max_shift)
        rec.update({"sx": round(sx, 3), "sy": round(sy, 3), "peak": round(peak, 3), "edge": edge})
        if kind == "dem":
            d = (np.round(ours) - ref)[valid]
            rec.update({"dz_median": float(np.median(d)), "dz_mad": float(np.median(np.abs(d - np.median(d))))})
            heights.append(rec["dz_median"])
        shifts.append(rec)
    out = summarize(shifts, res_x_m, res_y_m)
    if heights:
        out["dz_median_m"] = float(np.median(heights))  # ours (rounded) minus ESRI
    return out


def measure_dem_ortho(dem_cog: str, ortho_cog: str, lat: float, n: int = 768, max_shift: int = 8,
                      count: int = 9) -> dict:
    """Shift between our DEM and our ortho, on the DEM grid, via a fitted shading model.

    The ortho (averaged 4x4 onto the DEM grid) is modeled as a*dz/dx + b*dz/dy, a linearized
    Lambert shading whose a, b absorb the sun direction. Both are band-passed (blur 3 px,
    minus blur 41 px) so albedo patches and DEM post noise count less. east_m/north_m is
    how far the DEM would move to sit under the ortho's features.
    """
    res = DEM_GRID.res
    res_y_m = math.radians(res) * MARS_RADIUS_M
    res_x_m = res_y_m * math.cos(math.radians(lat))
    dgt = gdal.Open(dem_cog).GetGeoTransform()
    od = gdal.Open(ortho_cog)
    bp = lambda a: box_blur(a, 3) - box_blur(a, 41)
    shifts = []
    for x0, y0 in pick_windows(dem_cog, n, count=count, step=4):
        z = read(dem_cog, (dgt[0], dgt[3]), x0, y0, n, res)
        o = od.GetRasterBand(1).ReadAsArray(4 * x0, 4 * y0, 4 * n, 4 * n).astype(np.float64)
        o = o.reshape(n, 4, n, 4).mean(axis=(1, 3))  # ortho averaged onto the DEM grid
        valid = (z != 0) & (o != 0)
        if valid.mean() < 0.98:
            continue
        gy, gx = np.gradient(np.where(valid, z, z[valid].mean()))
        img = bp(np.where(valid, o, o[valid].mean()))
        gx, gy = bp(gx), bp(gy)
        sx = sy = 0.0
        for _ in range(3):  # fit shading at the current shift, then re-measure the shift
            ix, iy = int(round(sx)), int(round(sy))
            A = np.stack([np.roll(gx, (iy, ix), (0, 1)).ravel(), np.roll(gy, (iy, ix), (0, 1)).ravel()], 1)
            coef, *_ = np.linalg.lstsq(A, img.ravel(), rcond=None)
            sx, sy, peak, edge = xcorr_shift(img, coef[0] * gx + coef[1] * gy, max_shift)
        shifts.append({"x0": x0, "y0": y0, "sx": round(sx, 3), "sy": round(sy, 3), "peak": round(peak, 3),
                       "edge": edge, "shade_coef": [round(float(c), 4) for c in coef]})
    return summarize(shifts, res_x_m, res_y_m)


def run(dtm_id: str) -> dict:
    d = WORK / "cog" / dtm_id
    side_path = d / f"{dtm_id}.json"
    side = json.loads(side_path.read_text())
    w, s, e, n = side["grid"]["bounds_wsen"]
    lat = (s + n) / 2
    dem, ortho = str(d / side["dem"]["file"]), str(d / side["ortho"]["file"])
    off = {"convention": "displacement (east_m, north_m) to apply to our data to match the reference; "
                        "measured, not applied",
           "dem_ortho": measure_dem_ortho(dem, ortho, lat)}
    if str(side["inventory"].get("in_esri")).lower() == "true":
        off["esri_ortho"] = measure_esri(ortho, "ortho", lat, n=2048, max_shift=24, hp=15)
        off["esri_dem"] = measure_esri(dem, "dem", lat, n=512, max_shift=8, hp=15)
    side["offsets"] = off
    side_path.write_text(json.dumps(side, indent=1))
    return off


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dtm_id", nargs="*")
    a = p.parse_args()
    gdal.SetConfigOption("GDAL_HTTP_USERAGENT", "mars-imports-hirise-qa/0.1")
    ids = a.dtm_id or sorted(x.name for x in (WORK / "cog").iterdir() if x.is_dir())
    for dtm_id in ids:
        off = run(dtm_id)
        print(f"\n{dtm_id}")
        for k in ("dem_ortho", "esri_ortho", "esri_dem"):
            if k in off:
                o = off[k]
                print(f"  {k:10s} east {o.get('east_m', float('nan')):+7.3f} m  north {o.get('north_m', float('nan')):+7.3f} m"
                      f"  (spread {o.get('east_m_spread', float('nan')):.2f}/{o.get('north_m_spread', float('nan')):.2f},"
                      f" {o['used']} windows)" + (f"  dz {o['dz_median_m']:+.2f} m" if "dz_median_m" in o else ""))
                for wdw in o["windows"]:
                    print(f"      {wdw}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
