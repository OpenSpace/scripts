"""Stereo-choice check (phase 2): which of the two orthos did ESRI use per DTM?

For each DTM in data/stereo/sample.csv:
  1. download both reduced RED orthos (RED_C, ~30 MB each),
  2. read ESRI's HiRISE Local Set ortho over the footprint at TileLevel 13
     (~4 m/px) through GDAL's WMS driver (OpenSpace's hirisels.wms endpoint),
  3. warp both orthos onto exactly that pixel grid,
  4. score each against ESRI with normalized cross-correlation (NCC), on the
     raw image and on a high-pass version (less sensitive to stretch/contrast).
The two images are from different dates and lighting, so the true source scores
far higher. Then it tests candidate rules against the winners.

Runs in WSL with system GDAL + numpy only (no pip packages needed):
  python3 stereo_check.py
"""

import csv
import math
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # mars-imports/, for `common`
from common.crs import MARS_2000_SPHERE_WKT as MARS_GCS  # noqa: E402
from common.grid import level_res  # noqa: E402
from common.hirise import label_for  # noqa: E402

DATA = HERE.parent / "data" / "stereo"
LEVEL = 13
RES = level_res(LEVEL)  # degrees per pixel at that ESRI level
ESRI_WMS = f"""<GDAL_WMS>
  <Service name="TMS">
    <ServerUrl>http://astro.arcgis.com/arcgis/rest/services/OnMars/HiRISELS/base/MapServer/tile/${{z}}/${{y}}/${{x}}</ServerUrl>
  </Service>
  <DataWindow>
    <UpperLeftX>-180</UpperLeftX> <UpperLeftY>90</UpperLeftY>
    <LowerRightX>180</LowerRightX> <LowerRightY>-90</LowerRightY>
    <SizeX>83886080</SizeX> <SizeY>41943040</SizeY>
    <TileLevel>17</TileLevel> <YOrigin>top</YOrigin>
  </DataWindow>
  <Projection>{MARS_GCS}</Projection>
  <BlockSizeX>512</BlockSizeX> <BlockSizeY>512</BlockSizeY>
  <BandsCount>1</BandsCount>
  <MaxConnections>4</MaxConnections>
  <ZeroBlockHttpCodes>404,400</ZeroBlockHttpCodes>
  <Cache><Path>{Path.home() / '.cache' / 'hirise_wms'}</Path></Cache>
</GDAL_WMS>"""


def download(url: str, path: Path) -> None:
    if path.exists() and path.stat().st_size > 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "hirise-mosaic-stereo-check/0.1"})
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    tmp.replace(path)


def grid_bounds(row) -> tuple:
    """Footprint bounding box snapped outward to the ESRI level-13 pixel grid, lon in -180..180."""
    lo0, lo1 = float(row["min_lon"]), float(row["max_lon"])
    if lo0 > 180:
        lo0, lo1 = lo0 - 360, lo1 - 360
    la0, la1 = float(row["min_lat"]), float(row["max_lat"])
    x0 = -180 + math.floor((lo0 + 180) / RES) * RES
    x1 = -180 + math.ceil((lo1 + 180) / RES) * RES
    y1 = 90 - math.floor((90 - la1) / RES) * RES
    y0 = 90 - math.ceil((90 - la0) / RES) * RES
    return x0, y0, x1, y1


def warp(src: str, dst: Path, bounds, resample: str) -> np.ndarray:
    if not dst.exists():
        gdal.Warp(str(dst), src, format="GTiff", dstSRS=MARS_GCS, outputBounds=bounds,
                  xRes=RES, yRes=RES, resampleAlg=resample, srcNodata=0, dstNodata=0,
                  outputType=gdal.GDT_Byte, creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
    return gdal.Open(str(dst)).ReadAsArray().astype(np.float64)


def box_blur(a: np.ndarray, k: int) -> np.ndarray:
    pad = k // 2
    p = np.pad(a, pad, mode="edge")
    c = p.cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def erode(m: np.ndarray, n: int) -> np.ndarray:
    out = m.copy()
    for _ in range(n):
        o = out.copy()
        o[1:, :] &= out[:-1, :]
        o[:-1, :] &= out[1:, :]
        o[:, 1:] &= out[:, :-1]
        o[:, :-1] &= out[:, 1:]
        out = o
    return out


def ncc(a: np.ndarray, b: np.ndarray, m: np.ndarray) -> float:
    x, y = a[m], b[m]
    if x.size < 1000:
        return float("nan")
    x, y = x - x.mean(), y - y.mean()
    d = math.sqrt((x * x).sum() * (y * y).sum())
    return float((x * y).sum() / d) if d else float("nan")


def score(row) -> dict:
    dtm = row["dtm_id"]
    d = DATA / "work" / dtm
    d.mkdir(parents=True, exist_ok=True)
    bounds = grid_bounds(row)
    wms = DATA / "esri_hirisels.wms"
    esri = warp(str(wms), d / "esri.tif", bounds, "near")
    imgs = {}
    for side in ("left", "right"):
        url = row[f"{side}_reduced_url"]
        jp2 = DATA / "raw" / dtm / url.rsplit("/", 1)[1]
        download(url, jp2)
        # Open through the detached PDS label, never the JP2 alone (see common/hirise.py).
        lbl = Path(label_for(jp2))
        download(label_for(url), lbl)
        imgs[side] = warp(str(lbl), d / f"{side}.tif", bounds, "average")
    m = erode((esri > 0) & (imgs["left"] > 0) & (imgs["right"] > 0), 4)
    hp = {k: v - box_blur(v, 15) for k, v in (("esri", esri), *imgs.items())}
    out = {
        "dtm_id": dtm,
        "valid_px": int(m.sum()),
        "esri_px": int((esri > 0).sum()),
        "ncc_left": ncc(esri, imgs["left"], m),
        "ncc_right": ncc(esri, imgs["right"], m),
        "hp_left": ncc(hp["esri"], hp["left"], m),
        "hp_right": ncc(hp["esri"], hp["right"], m),
    }
    if out["valid_px"] < 10000 or any(math.isnan(out[k]) for k in ("hp_left", "hp_right", "ncc_left", "ncc_right")):
        # Don't cache an empty ESRI read: let the next run fetch it again.
        (d / "esri.tif").unlink(missing_ok=True)
        raise RuntimeError(f"too few valid pixels ({out['valid_px']}, ESRI {out['esri_px']})")
    out["winner"] = "left" if out["hp_left"] > out["hp_right"] else "right"
    out["winner_raw"] = "left" if out["ncc_left"] > out["ncc_right"] else "right"
    out["margin_hp"] = abs(out["hp_left"] - out["hp_right"])
    return out


FINE_LEVEL = 15  # ~1 m/px, the reduced orthos' native scale
FINE_RES = level_res(FINE_LEVEL)
WINDOW = 1024  # px per side, ~1 km


MAX_SHIFT = 6


def best_shift(ref: np.ndarray, img: np.ndarray, m: np.ndarray):
    """Max NCC over integer shifts of img within +-MAX_SHIFT px; returns (ncc, 'dx,dy')."""
    s = MAX_SHIFT
    h, w = ref.shape
    core = np.zeros_like(m)
    core[s:h - s, s:w - s] = m[s:h - s, s:w - s]
    best, arg = -2.0, None
    for dy in range(-s, s + 1):
        for dx in range(-s, s + 1):
            shifted = np.roll(np.roll(img, dy, 0), dx, 1)
            sm = core & np.roll(np.roll(m, dy, 0), dx, 1)
            v = ncc(ref, shifted, sm)
            if not math.isnan(v) and v > best:
                best, arg = v, f"{dx},{dy}"
    return (best if arg else float("nan")), arg


def window_centers(row) -> list:
    """Footprint centroid and points 35% of the way to corners 1 and 3 (along the strip)."""
    cs = [(float(row[f"c{i}_lat"]), float(row[f"c{i}_lon"])) for i in range(1, 5)]
    lat = sum(c[0] for c in cs) / 4
    lon = sum(c[1] for c in cs) / 4
    pts = [(lat, lon)]
    for i in (0, 2):
        pts.append((lat + 0.35 * (cs[i][0] - lat), lon + 0.35 * (cs[i][1] - lon)))
    return [(la, lo - 360 if lo > 180 else lo) for la, lo in pts]


def score_fine(row) -> dict:
    """1 m/px comparison in three ~1 km windows; one winner per window."""
    dtm = row["dtm_id"]
    d = DATA / "work_fine" / dtm
    d.mkdir(parents=True, exist_ok=True)
    out = {"dtm_id": dtm}
    winners = []
    for k, (la, lo) in enumerate(window_centers(row)):
        cx = -180 + math.floor((lo + 180) / FINE_RES) * FINE_RES
        cy = 90 - math.floor((90 - la) / FINE_RES) * FINE_RES
        h = WINDOW // 2 * FINE_RES
        b = (cx - h, cy - h, cx + h, cy + h)
        arrs = {}
        for name, src, rs in [("esri", str(DATA / "esri_hirisels.wms"), "near"),
                              ("left", None, "bilinear"), ("right", None, "bilinear")]:
            if src is None:
                url = row[f"{name}_reduced_url"]
                src = label_for(DATA / "raw" / dtm / url.rsplit("/", 1)[1])
            dst = d / f"w{k}_{name}.tif"
            if not dst.exists():
                gdal.Warp(str(dst), src, format="GTiff", dstSRS=MARS_GCS, outputBounds=b,
                          xRes=FINE_RES, yRes=FINE_RES, resampleAlg=rs, srcNodata=0, dstNodata=0,
                          outputType=gdal.GDT_Byte)
            arrs[name] = gdal.Open(str(dst)).ReadAsArray().astype(np.float64)
        m = erode((arrs["esri"] > 0) & (arrs["left"] > 0) & (arrs["right"] > 0), 8)
        hp = {n: a - box_blur(a, 9) for n, a in arrs.items()}
        (sl, dl), (sr, dr) = best_shift(hp["esri"], hp["left"], m), best_shift(hp["esri"], hp["right"], m)
        out[f"w{k}_left"], out[f"w{k}_right"], out[f"w{k}_px"] = sl, sr, int(m.sum())
        out[f"w{k}_shift_left"], out[f"w{k}_shift_right"] = dl, dr
        if m.sum() > 100000 and not (math.isnan(sl) or math.isnan(sr)):
            winners.append("left" if sl > sr else "right")
    out["fine_winners"] = "/".join(winners)
    out["fine_winner"] = winners[0] if winners and len(set(winners)) == 1 else ("mixed" if winners else "")
    return out


def main_fine():
    rows = list(csv.DictReader(open(DATA / "sample.csv")))
    results = []
    for i, row in enumerate(rows, 1):
        try:
            r = score_fine(row)
        except Exception as e:
            r = {"dtm_id": row["dtm_id"], "error": str(e), "fine_winner": ""}
        r.update({k: row[k] for k in ("left_emission", "right_emission", "left_time", "right_time")})
        wins = " ".join(f"{r.get(f'w{k}_left', float('nan')):.2f}({r.get(f'w{k}_shift_left')})/"
                        f"{r.get(f'w{k}_right', float('nan')):.2f}({r.get(f'w{k}_shift_right')})"
                        for k in range(3))
        print(f"[{i}/{len(rows)}] {row['dtm_id']}  L/R per window: {wins}  -> {r['fine_winner']} "
              f"{r.get('error', '')}", flush=True)
        results.append(r)
    keys = list(dict.fromkeys(k for r in results for k in r))
    with open(DATA / "results_fine.csv", "w", newline="") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(results)
    ok = [r for r in results if r["fine_winner"] in ("left", "right")]
    later = lambda r: "right" if r["left_time"] <= r["right_time"] else "left"
    lowem = lambda r: "left" if float(r["left_emission"]) <= float(r["right_emission"]) else "right"
    print(f"\n{len(ok)} consistent across windows, "
          f"{sum(r['fine_winner'] == 'mixed' for r in results)} mixed, "
          f"{sum(r['fine_winner'] == '' for r in results)} unscored")
    for name, f in [("later image", later), ("lower emission", lowem), ("left (first in name)", lambda r: "left")]:
        print(f"  {name:22s} {sum(f(r) == r['fine_winner'] for r in ok)}/{len(ok)}")


def main():
    if "--fine" in sys.argv:
        gdal.SetConfigOption("GDAL_HTTP_USERAGENT", "hirise-mosaic-stereo-check/0.1")
        (DATA / "esri_hirisels.wms").write_text(ESRI_WMS)
        return main_fine()
    gdal.SetConfigOption("GDAL_HTTP_USERAGENT", "hirise-mosaic-stereo-check/0.1")
    gdal.SetConfigOption("GDAL_CACHEMAX", "512")
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "esri_hirisels.wms").write_text(ESRI_WMS)
    rows = list(csv.DictReader(open(DATA / "sample.csv")))
    results = []
    for i, row in enumerate(rows, 1):
        print(f"[{i}/{len(rows)}] {row['dtm_id']}", flush=True)
        try:
            r = score(row)
        except Exception as e:  # keep going; report at the end
            print(f"   FAILED: {e}", flush=True)
            r = {"dtm_id": row["dtm_id"], "error": str(e)}
        r.update({k: row[k] for k in ("left_obs", "right_obs", "left_emission", "right_emission",
                                      "left_incidence", "right_incidence", "left_time", "right_time",
                                      "map_scale_m", "lat_band", "year")})
        if "winner" in r:
            print(f"   hp L={r['hp_left']:.3f} R={r['hp_right']:.3f}  raw L={r['ncc_left']:.3f} "
                  f"R={r['ncc_right']:.3f}  -> {r['winner']}  ({r['valid_px']} px)", flush=True)
        results.append(r)

    keys = list(dict.fromkeys(k for r in results for k in r))
    with open(DATA / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(results)

    ok = [r for r in results if "winner" in r]
    rules = {
        "lower emission": lambda r: "left" if float(r["left_emission"]) <= float(r["right_emission"]) else "right",
        "higher emission": lambda r: "right" if float(r["left_emission"]) <= float(r["right_emission"]) else "left",
        "left (first in DTM name)": lambda r: "left",
        "right (second in DTM name)": lambda r: "right",
        "earlier image": lambda r: "left" if r["left_time"] <= r["right_time"] else "right",
        "later image": lambda r: "right" if r["left_time"] <= r["right_time"] else "left",
        "lower incidence": lambda r: "left" if float(r["left_incidence"]) <= float(r["right_incidence"]) else "right",
        "higher incidence": lambda r: "right" if float(r["left_incidence"]) <= float(r["right_incidence"]) else "left",
    }
    print(f"\n{len(ok)}/{len(results)} scored; raw and high-pass agree on "
          f"{sum(r['winner'] == r['winner_raw'] for r in ok)}")
    for name, f in rules.items():
        print(f"  {name:28s} {sum(f(r) == r['winner'] for r in ok)}/{len(ok)}")


if __name__ == "__main__":
    sys.exit(main())
