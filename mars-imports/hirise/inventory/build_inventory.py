"""Build the HiRISE DTM inventory (phase 1 of the HiRISE mosaic plan).

Sources:
  * PDS cumulative indexes (DTMCUMINDEX, RDRCUMINDEX) from the UA HiRISE archive:
    every DTM and ortho product, footprints, projection, scale, and per-observation
    emission/incidence angles and times.
  * One directory listing per DTM: file sizes and release (file) dates.
  * ESRI HiRISE Local Set ortho tiles (the endpoint in OpenSpace's hirisels.wms):
    sampled at 5 points inside each footprint to tell whether ESRI's 2018 set
    already contains the DTM.

Every network step is cached under data/, so reruns only fetch what is missing.

Usage:
  python build_inventory.py                 # full run
  python build_inventory.py --limit 20      # quick test on the first 20 DTMs
  python build_inventory.py --skip-esri     # no ESRI probing
"""

from __future__ import annotations

import argparse
import io
import json
import math
import re
import sys
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # mars-imports/, for `common`
from common.crs import lon180  # noqa: E402
from common.grid import ORTHO_GRID, TILE  # noqa: E402
from common.hirise import PDS_ROOT  # noqa: E402

INDEX_URL = PDS_ROOT + "INDEX/"
ESRI_ORTHO = "http://astro.arcgis.com/arcgis/rest/services/OnMars/HiRISELS/base/MapServer/tile"
ESRI_PROBE_LEVEL = 12  # ~8 m/px, 512 px tile ~4 km
USER_AGENT = "mars-imports-hirise-inventory/0.1 (python-requests)"

DATA = HERE.parent / "data"
INDEX_DIR = DATA / "pds_index"
CACHE_DIR = DATA / "cache"

_session_local = threading.local()


def session() -> requests.Session:
    s = getattr(_session_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = USER_AGENT
        _session_local.s = s
    return s


def get(url: str, *, timeout: float = 60, tries: int = 5, ok404: bool = False) -> requests.Response:
    delay = 2.0
    for attempt in range(tries):
        try:
            r = session().get(url, timeout=timeout)
            if r.status_code == 200 or (ok404 and r.status_code == 404):
                return r
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            if attempt == tries - 1:
                raise
            print(f"  retry {attempt + 1} for {url}: {e}", file=sys.stderr)
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


# --------------------------------------------------------------------------- PDS index tables

def fetch_index(name: str, refresh: bool) -> None:
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    for ext in (".LBL", ".TAB"):
        path = INDEX_DIR / (name + ext)
        if path.exists() and not refresh:
            continue
        print(f"downloading {name}{ext}")
        with session().get(INDEX_URL + name + ext, stream=True, timeout=120) as r:
            r.raise_for_status()
            tmp = path.with_suffix(ext + ".part")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
            tmp.replace(path)


def label_columns(lbl: Path) -> list[tuple[str, int, int]]:
    """(name, start_byte (1-based), bytes) for each COLUMN object in a PDS3 label."""
    cols, cur = [], None
    for line in lbl.read_text(errors="replace").splitlines():
        s = line.strip()
        if s == "OBJECT = COLUMN":
            cur = {}
        elif s == "END_OBJECT" and cur is not None:
            cols.append((cur["NAME"], int(cur["START_BYTE"]), int(cur["BYTES"])))
            cur = None
        elif cur is not None and "=" in s:
            k, v = (x.strip() for x in s.split("=", 1))
            if k in ("NAME", "START_BYTE", "BYTES"):
                cur[k] = v
    return cols


def read_table(name: str, want: list[str] | None = None, row_filter=None) -> pd.DataFrame:
    """Parse a PDS index table as quoted CSV, naming columns in label order.

    The labels' START_BYTE/BYTES are not exact for every row (long DTM file names
    overflow), but the rows are well-formed comma-separated quoted fields.
    """
    import csv

    names = [c[0] for c in label_columns(INDEX_DIR / f"{name}.LBL")]
    keep = [i for i, n in enumerate(names) if not want or n in want]
    rows = []
    with open(INDEX_DIR / f"{name}.TAB", "r", encoding="latin-1", newline="") as f:
        lines = (ln for ln in f if not row_filter or row_filter(ln))
        for fields in csv.reader(lines, skipinitialspace=True):
            if len(fields) != len(names):
                raise ValueError(f"{name}: expected {len(names)} fields, got {len(fields)}: {fields[:3]}")
            rows.append({names[i]: fields[i].strip() for i in keep})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- geometry helpers

def to_vec(lat: float, lon: float) -> tuple[float, float, float]:
    la, lo = math.radians(lat), math.radians(lon)
    return (math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la))


def to_latlon(v) -> tuple[float, float]:
    x, y, z = v
    n = math.sqrt(x * x + y * y + z * z)
    return math.degrees(math.asin(z / n)), math.degrees(math.atan2(y, x)) % 360.0


def lerp_vec(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def inside_quad(p, quad) -> bool:
    """Point-in-convex-spherical-quad, either winding."""
    signs = [dot(cross(quad[i], quad[(i + 1) % 4]), p) for i in range(4)]
    return all(s >= 0 for s in signs) or all(s <= 0 for s in signs)


def corners(row) -> list[tuple[float, float]]:
    return [(float(row[f"CORNER{i}_LATITUDE"]), float(row[f"CORNER{i}_LONGITUDE"])) for i in range(1, 5)]


def probe_points(cs: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Centroid plus points 60% of the way to each corner."""
    vs = [to_vec(*c) for c in cs]
    cen = tuple(sum(v[i] for v in vs) / 4 for i in range(3))
    pts = [cen] + [lerp_vec(cen, v, 0.6) for v in vs]
    return [to_latlon(p) for p in pts]


# --------------------------------------------------------------------------- build DTM table

def build_dtm_table() -> pd.DataFrame:
    want = None
    df = read_table("DTMCUMINDEX", want)
    df["path"] = df["FILE_NAME_SPECIFICATION"]
    df["dir"] = df["path"].str.rsplit("/", n=1).str[0]
    df["DATA_TYPE"] = df["DATA_TYPE"].str.upper()

    dtms = df[df["DATA_TYPE"] == "DTM"].copy()
    dtms["version"] = dtms["PRODUCT_ID"].str[-2:].astype(int)
    # Keep the highest version per directory; remember the rest.
    dtms = dtms.sort_values(["dir", "version"])
    superseded = dtms.groupby("dir")["PRODUCT_ID"].apply(lambda s: ";".join(s.iloc[:-1]))
    dtms = dtms.groupby("dir").tail(1).set_index("dir")
    dtms["superseded"] = superseded

    orthos = df[df["DATA_TYPE"] == "ORTHOIMAGE"].copy()
    m = orthos["PRODUCT_ID"].str.extract(r"^(?P<obs>[A-Z]+_\d+_\d+)_(?P<band>RED|IRB)_(?P<kind>[A-D])_(?P<ver>\d+)_ORTHO$")
    orthos = orthos.join(m)
    orthos["ver"] = pd.to_numeric(orthos["ver"], errors="coerce")

    out = []
    for d, r in dtms.iterrows():
        o = orthos[(orthos["dir"] == d)]
        # Prefer orthos made from the kept DTM version; fall back to anything in the dir.
        o_match = o[o["SOURCE_DTM_PRODUCT_ID"] == r["PRODUCT_ID"]]
        if len(o_match):
            o = o_match
        rec = OrderedDict(
            dtm_id=r["PRODUCT_ID"],
            dtm_type=r["PRODUCT_ID"][:5],
            dir=d,
            dtm_url=PDS_ROOT + r["path"],
            superseded=r["superseded"],
            projection=r["MAP_PROJECTION_TYPE"],
            map_scale_m=float(r["MAP_SCALE"]),
            proj_center_lat=float(r["PROJECTION_CENTER_LATITUDE"]),
            proj_center_lon=float(r["PROJECTION_CENTER_LONGITUDE"]),
            min_lat=float(r["MINIMUM_LATITUDE"]),
            max_lat=float(r["MAXIMUM_LATITUDE"]),
            min_lon=float(r["MINIMUM_LONGITUDE"]),
            max_lon=float(r["MAXIMUM_LONGITUDE"]),
            lines=int(r["IMAGE_LINES"]),
            samples=int(r["LINE_SAMPLES"]),
            left_obs=r["LEFT_OBSERVATION_ID"],
            right_obs=r["RIGHT_OBSERVATION_ID"],
            rationale=r["RATIONALE_DESC"],
        )
        for i, (la, lo) in enumerate(corners(r), 1):
            rec[f"c{i}_lat"], rec[f"c{i}_lon"] = la, lo
        for side in ("left", "right"):
            obs = rec[f"{side}_obs"]
            red = o[(o["obs"] == obs) & (o["band"] == "RED")].sort_values("ver")
            full = red[red["kind"].isin(["A", "B"])].sort_values(["kind", "ver"])  # A (finest) first
            # Highest version of the finest kind available.
            if len(full):
                best_kind = full["kind"].iloc[0]
                f = full[full["kind"] == best_kind].iloc[-1]
                rec[f"{side}_ortho_url"] = PDS_ROOT + f["path"]
                rec[f"{side}_ortho_kind"] = f"RED_{best_kind}"
                rec[f"{side}_ortho_scale_m"] = float(f["MAP_SCALE"])
            else:
                rec[f"{side}_ortho_url"] = rec[f"{side}_ortho_kind"] = ""
                rec[f"{side}_ortho_scale_m"] = math.nan
            red_small = red[red["kind"].isin(["C", "D"])]
            if len(red_small):  # prefer C (reduced from A), highest version
                k = "C" if (red_small["kind"] == "C").any() else "D"
                rec[f"{side}_reduced_url"] = PDS_ROOT + red_small[red_small["kind"] == k]["path"].iloc[-1]
            else:
                rec[f"{side}_reduced_url"] = ""
            rec[f"{side}_has_irb"] = bool(((o["obs"] == obs) & (o["band"] == "IRB")).any())
        out.append(rec)
    return pd.DataFrame(out)


def join_observations(inv: pd.DataFrame) -> pd.DataFrame:
    obs_ids = set(inv["left_obs"]) | set(inv["right_obs"])
    print(f"reading RDRCUMINDEX for {len(obs_ids)} observations")
    rdr = read_table(
        "RDRCUMINDEX",
        ["OBSERVATION_ID", "PRODUCT_ID", "PRODUCT_VERSION_ID", "START_TIME", "EMISSION_ANGLE",
         "INCIDENCE_ANGLE", "SUB_SOLAR_AZIMUTH"],
        row_filter=lambda line: "_RED" in line[100:150],
    )
    rdr = rdr[rdr["PRODUCT_ID"].str.endswith("_RED") & rdr["OBSERVATION_ID"].isin(obs_ids)]
    rdr["v"] = pd.to_numeric(rdr["PRODUCT_VERSION_ID"], errors="coerce")
    rdr = rdr.sort_values("v").groupby("OBSERVATION_ID").tail(1).set_index("OBSERVATION_ID")
    for side in ("left", "right"):
        j = rdr.reindex(inv[f"{side}_obs"])
        inv[f"{side}_emission"] = pd.to_numeric(j["EMISSION_ANGLE"].values, errors="coerce")
        inv[f"{side}_incidence"] = pd.to_numeric(j["INCIDENCE_ANGLE"].values, errors="coerce")
        inv[f"{side}_time"] = j["START_TIME"].values
    return inv


# --------------------------------------------------------------------------- directory listings

LISTING_RE = re.compile(r'<a href="([^"/]+)">[^<]*</a>\s+(\d{2}-\w{3}-\d{4} \d{2}:\d{2})\s+(\d+|-)')


def fetch_listings(inv: pd.DataFrame, workers: int) -> dict:
    cache_path = CACHE_DIR / "listings.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    todo = [d for d in inv["dir"] if d not in cache]
    print(f"directory listings: {len(inv) - len(todo)} cached, {len(todo)} to fetch")
    lock = threading.Lock()

    def one(d):
        r = get(PDS_ROOT + d + "/")
        files = {n: {"date": dt, "bytes": int(b)} for n, dt, b in LISTING_RE.findall(r.text) if b != "-"}
        with lock:
            cache[d] = files

    with ThreadPoolExecutor(workers) as ex:
        for i, _ in enumerate(ex.map(one, todo), 1):
            if i % 100 == 0:
                print(f"  {i}/{len(todo)}")
                save_json(cache_path, cache)
    save_json(cache_path, cache)
    return cache


def add_listing_info(inv: pd.DataFrame, listings: dict) -> pd.DataFrame:
    def size_of(url: str, d: str):
        if not url:
            return math.nan
        return listings.get(d, {}).get(url.rsplit("/", 1)[1], {}).get("bytes", math.nan)

    inv["dtm_bytes"] = [size_of(u, d) for u, d in zip(inv["dtm_url"], inv["dir"])]
    inv["dtm_date"] = [
        pd.to_datetime(listings.get(d, {}).get(u.rsplit("/", 1)[1], {}).get("date"), format="%d-%b-%Y %H:%M")
        for u, d in zip(inv["dtm_url"], inv["dir"])
    ]
    for side in ("left", "right"):
        inv[f"{side}_ortho_bytes"] = [size_of(u, d) for u, d in zip(inv[f"{side}_ortho_url"], inv["dir"])]
        inv[f"{side}_reduced_bytes"] = [size_of(u, d) for u, d in zip(inv[f"{side}_reduced_url"], inv["dir"])]
    return inv


# --------------------------------------------------------------------------- ESRI membership

class TileCache:
    def __init__(self, n=512):
        self.n, self.d, self.lock = n, OrderedDict(), threading.Lock()

    def get(self, key, fetch):
        with self.lock:
            if key in self.d:
                self.d.move_to_end(key)
                return self.d[key]
        val = fetch()
        with self.lock:
            self.d[key] = val
            if len(self.d) > self.n:
                self.d.popitem(last=False)
        return val


def esri_pixel(lat: float, lon: float, tiles: TileCache, z: int = ESRI_PROBE_LEVEL):
    """Value of ESRI's ortho at (lat, lon east 0-360); 0 means no data."""
    from PIL import Image

    _, ty, tx = ORTHO_GRID.tile(lat, lon180(lon), z)
    res = 360.0 / (640 * 2 ** z)
    px, py = int((lon180(lon) + 180.0) / res), int((90.0 - lat) / res)

    def fetch():
        r = get(f"{ESRI_ORTHO}/{z}/{ty}/{tx}", ok404=True)
        if r.status_code == 404 or len(r.content) < 200:
            return None
        return Image.open(io.BytesIO(r.content)).convert("L")

    img = tiles.get((z, ty, tx), fetch)
    if img is None:
        return 0
    # Max over a 3x3 window: tolerant of a JPEG-darkened pixel or a sub-pixel offset.
    x0, y0 = px % TILE, py % TILE
    vals = [img.getpixel((min(max(x0 + dx, 0), TILE - 1), min(max(y0 + dy, 0), TILE - 1)))
            for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    return max(vals)


def probe_esri(inv: pd.DataFrame, workers: int) -> pd.DataFrame:
    cache_path = CACHE_DIR / "esri_probe.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    tiles = TileCache()
    lock = threading.Lock()
    todo = [r for _, r in inv.iterrows() if r["dtm_id"] not in cache]
    print(f"ESRI probe: {len(inv) - len(todo)} cached, {len(todo)} to probe")

    def one(r):
        cs = [(r[f"c{i}_lat"], r[f"c{i}_lon"]) for i in range(1, 5)]
        vals = [int(esri_pixel(la, lo, tiles)) for la, lo in probe_points(cs)]
        with lock:
            cache[r["dtm_id"]] = vals

    with ThreadPoolExecutor(workers) as ex:
        for i, _ in enumerate(ex.map(one, todo), 1):
            if i % 50 == 0:
                print(f"  {i}/{len(todo)}")
                save_json(cache_path, cache)
    save_json(cache_path, cache)

    inv["esri_points_covered"] = [sum(v > 0 for v in cache.get(d, [])) if d in cache else math.nan
                                  for d in inv["dtm_id"]]
    inv["in_esri"] = inv["esri_points_covered"] >= 4
    return inv


def flag_overlaps(inv: pd.DataFrame) -> pd.DataFrame:
    """overlap_ids: other DTMs whose footprint contains any of this DTM's probe points.

    An overlapped DTM's ESRI result is ambiguous: ESRI coverage there may come from
    the other DTM.
    """
    quads = [[to_vec(r[f"c{i}_lat"], r[f"c{i}_lon"]) for i in range(1, 5)] for _, r in inv.iterrows()]
    boxes = list(zip(inv["min_lat"], inv["max_lat"]))
    probes = [[to_vec(*p) for p in probe_points([(r[f"c{i}_lat"], r[f"c{i}_lon"]) for i in range(1, 5)])]
              for _, r in inv.iterrows()]
    centers = [to_vec(*to_latlon(tuple(sum(v[k] for v in q) / 4 for k in range(3)))) for q in quads]
    ids = list(inv["dtm_id"])
    result = []
    for a in range(len(inv)):
        hits = []
        for b in range(len(inv)):
            if a == b or boxes[a][1] < boxes[b][0] - 0.5 or boxes[a][0] > boxes[b][1] + 0.5:
                continue
            if dot(centers[a], centers[b]) < math.cos(math.radians(1.0)):  # >1 degree apart (~60 km)
                continue
            if any(inside_quad(p, quads[b]) for p in probes[a]):
                hits.append(ids[b])
        result.append(";".join(hits))
    inv["overlap_ids"] = result
    return inv


# --------------------------------------------------------------------------- output

def choose_ortho(inv: pd.DataFrame) -> pd.DataFrame:
    """The later of the two stereo images (acquired second).

    The stereo-choice check (phase 2) found ESRI used the later image for 13 of 15
    sampled DTMs; lower emission angle matched only 7 of 15.
    """
    left_better = inv["left_time"].fillna("") > inv["right_time"].fillna("")
    left_ok = inv["left_ortho_url"] != ""
    right_ok = inv["right_ortho_url"] != ""
    pick_left = (left_better & left_ok) | ~right_ok
    for col in ("obs", "ortho_url", "ortho_kind", "ortho_scale_m", "ortho_bytes", "reduced_url", "emission"):
        inv[f"chosen_{col}"] = inv[f"left_{col}"].where(pick_left, inv[f"right_{col}"])
    inv.loc[~left_ok & ~right_ok, ["chosen_obs", "chosen_ortho_url"]] = ""
    return inv


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj))
    tmp.replace(path)


def summarize(inv: pd.DataFrame) -> dict:
    gb = 1e9
    s = {
        "dtm_count": int(len(inv)),
        "superseded_versions_dropped": int(inv["superseded"].fillna("").str.len().gt(0).sum()),
        "projection": inv["projection"].value_counts().to_dict(),
        "dtm_type": inv["dtm_type"].value_counts().to_dict(),
        "dtm_scale_m": inv["map_scale_m"].round(0).value_counts().sort_index().to_dict(),
        "chosen_ortho_kind": inv["chosen_ortho_kind"].value_counts().to_dict(),
        "missing_ortho": int((inv["chosen_ortho_url"] == "").sum()),
        "missing_emission": int(inv["chosen_emission"].isna().sum()),
        "missing_sizes": int(inv["dtm_bytes"].isna().sum()),
        "dtm_gb": round(inv["dtm_bytes"].sum() / gb, 1),
        "chosen_ortho_gb": round(inv["chosen_ortho_bytes"].sum() / gb, 1),
        "both_full_orthos_gb": round((inv["left_ortho_bytes"].sum() + inv["right_ortho_bytes"].sum()) / gb, 1),
        "largest_chosen_ortho_gb": round(inv["chosen_ortho_bytes"].max() / gb, 2),
        "largest_dtm_gb": round(inv["dtm_bytes"].max() / gb, 2),
        "has_irb_either_side": int((inv["left_has_irb"] | inv["right_has_irb"]).sum()),
        "dtm_release_year": inv["dtm_date"].dt.year.value_counts().sort_index().to_dict(),
    }
    s["download_total_gb"] = round(s["dtm_gb"] + s["chosen_ortho_gb"], 1)
    if "in_esri" in inv:
        probed = inv["esri_points_covered"].notna()
        clean = probed & (inv["overlap_ids"] == "")
        s["esri"] = {
            "probed": int(probed.sum()),
            "in_esri": int(inv.loc[probed, "in_esri"].sum()),
            "not_in_esri": int((probed & ~inv["in_esri"]).sum()),
            "partial_1_to_3_points": int(inv["esri_points_covered"].between(1, 3).sum()),
            "no_overlap_in_esri": int((clean & inv["in_esri"]).sum()),
            "no_overlap_not_in_esri": int((clean & ~inv["in_esri"]).sum()),
            "in_esri_by_release_year": inv[probed].groupby(inv["dtm_date"].dt.year)["in_esri"]
            .agg(["sum", "count"]).astype(int).apply(lambda r: f"{r['sum']}/{r['count']}", axis=1).to_dict(),
            "latest_release_in_esri": str(inv.loc[probed & inv["in_esri"], "dtm_date"].max()),
        }
    return s


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, help="only the first N DTMs (for testing)")
    ap.add_argument("--refresh-index", action="store_true", help="re-download the PDS index tables")
    ap.add_argument("--skip-esri", action="store_true")
    ap.add_argument("--pds-workers", type=int, default=4, help="concurrent requests to the UA archive")
    ap.add_argument("--esri-workers", type=int, default=4, help="concurrent requests to ESRI")
    ap.add_argument("--out", type=Path, default=DATA / "inventory.csv")
    args = ap.parse_args()

    fetch_index("DTMCUMINDEX", args.refresh_index)
    fetch_index("RDRCUMINDEX", args.refresh_index)

    inv = build_dtm_table()
    if args.limit:
        inv = inv.head(args.limit).copy()
    print(f"{len(inv)} DTMs")
    inv = join_observations(inv)
    inv = add_listing_info(inv, fetch_listings(inv, args.pds_workers))
    inv = choose_ortho(inv)
    inv = flag_overlaps(inv)
    if not args.skip_esri:
        inv = probe_esri(inv, args.esri_workers)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    inv.to_csv(args.out, index=False)
    summary = summarize(inv)
    save_json(args.out.with_name(args.out.stem + "_summary.json"), summary)
    print(f"wrote {args.out}")
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
