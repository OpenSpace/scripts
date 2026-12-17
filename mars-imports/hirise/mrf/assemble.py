"""Assemble per-DTM tile packages into the two global MRFs, then can the indexes for transfer.

  python3 mrf/assemble.py create                     # empty global MRFs (sparse .idx)
  python3 mrf/assemble.py add [dtm_id ...]           # append packages, any order (default: all)
  python3 mrf/assemble.py resolve                    # merge pages more than one DTM touched
  python3 mrf/assemble.py overviews [--workers N]    # build overviews over changed pages
  python3 mrf/assemble.py can                        # canned indexes (.ix) for Globus / mod_mrf
  python3 mrf/assemble.py publish DEST               # copy header, data file and .ix

Two MRFs on the ESRI HiRISE Local Set grid (common.grid), 512 px pages, nodata 0:
  HiRISE_DEM    Float32 meters above the areoid, LERC2 (.lrc), max error tiles.DEM_MAX_ERROR
  HiRISE_Ortho  Byte (.ppg). JPEG was dropped: plain decoders (GDAL WMS) do not see the
                MRF zero mask, so edges fringe
Page encoding lives in mrf/tiles.py; per-DTM jobs cut packages, so this script mostly copies.

This script writes the MRF data file and index itself. An MRF index is one 16-byte entry
per page (big-endian uint64 offset, uint64 size; size 0 = empty), level by level from the
base, each level row-major. The data file is append-only; a rewritten page leaves its old
copy behind as dead space. GDAL must not have the MRF open for writing at the same time.

add      Appends each package page whose slot is free and records its owner. A page whose
         slot is already taken is kept as a piece in <mrf>/pieces/ (with the owner's page,
         copied there the first time), so the result does not depend on arrival order.
         Packages can be added while per-DTM jobs are still running.
resolve  For each contested page, merges all its pieces per pixel in priority order
         (2 m before 1 m, older release before newer: later wins) and appends the result.
         Pieces are kept, so later adds and resolves stay correct.
overviews  Rebuilds every overview page above a changed base page, level by level: each
         page from its 4 children, nodata-aware 2x2 mean. Encoding runs in worker processes.

State (owners, pieces, dirty pages) is in <mrf>/assembly.sqlite. Every step is idempotent:
rerun it after a crash.

The MRFs must live on a file system with sparse files (xfs on the NRP PVC, ext4 in WSL;
never /mnt/c or S3): the ortho .idx is ~290 GB nominal, nearly all holes.
"""

import argparse
import json
import math
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
from common.crs import MARS_2000_SPHERE_WKT  # noqa: E402
from common.grid import DEM_GRID, ORTHO_GRID, TILE  # noqa: E402
import tiles  # noqa: E402

WORK = Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work" / "hirise"))
MRF_DIR = Path(os.environ.get("HIRISE_MRF_DIR", WORK / "mrf"))
BIN = Path(os.environ.get("MRF_BIN", Path.home() / "bin"))

LAYERS = {
    "dem": {"name": "HiRISE_DEM", "grid": DEM_GRID, "dtype": gdal.GDT_Float32, "ext": "lrc",
            "opts": ["COMPRESS=LERC", f"OPTIONS=LERC_PREC={tiles.DEM_MAX_ERROR}"]},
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
        for f in (p, p.with_suffix(".idx"), p.with_suffix("." + L["ext"]), p.with_suffix(".ix")):
            f.unlink(missing_ok=True)  # GDAL does not truncate an existing data file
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
    if force:
        db_path().unlink(missing_ok=True)
        shutil.rmtree(MRF_DIR / "pieces", ignore_errors=True)


# ---------------------------------------------------------------- raw MRF access

class Pages:
    """Direct page access to one MRF: read and append pages, write index entries."""

    def __init__(self, kind: str):
        p = mrf_path(kind)
        ds = gdal.Open(str(p))
        b = ds.GetRasterBand(1)
        sizes = [(ds.RasterXSize, ds.RasterYSize)] + [
            (b.GetOverview(i).XSize, b.GetOverview(i).YSize) for i in range(b.GetOverviewCount())]
        ds = None
        self.kind = kind
        self.cols = [math.ceil(w / TILE) for w, _ in sizes]
        self.rows = [math.ceil(h / TILE) for _, h in sizes]
        self.start = np.cumsum([0] + [c * r for c, r in zip(self.cols, self.rows)]).tolist()
        self.levels = len(sizes)
        idx, data = p.with_suffix(".idx"), p.with_suffix("." + LAYERS[kind]["ext"])
        if idx.stat().st_size != self.start[-1] * 16:
            raise RuntimeError(f"{idx}: size does not match the expected index layout")
        self.idx = open(idx, "r+b")
        self.data = open(data, "r+b" if data.exists() else "w+b")
        self.data.seek(0, 2)

    def _entry(self, level: int, row: int, col: int) -> int:
        return (self.start[level] + row * self.cols[level] + col) * 16

    def get(self, level: int, row: int, col: int):
        self.idx.seek(self._entry(level, row, col))
        off, size = struct.unpack(">QQ", self.idx.read(16))
        if size == 0:
            return None
        self.data.seek(off)
        page = self.data.read(size)
        self.data.seek(0, 2)
        return page

    def put(self, level: int, row: int, col: int, page: bytes) -> None:
        off = self.data.tell()
        self.data.write(page)
        self.idx.seek(self._entry(level, row, col))
        self.idx.write(struct.pack(">QQ", off, len(page)))

    def flush(self) -> None:
        self.data.flush()
        os.fsync(self.data.fileno())
        self.idx.flush()
        os.fsync(self.idx.fileno())

    def close(self) -> None:
        self.flush()
        self.idx.close()
        self.data.close()


# ---------------------------------------------------------------- state

def db_path() -> Path:
    return MRF_DIR / "assembly.sqlite"


def connect() -> sqlite3.Connection:
    MRF_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path())
    db.executescript("""
        CREATE TABLE IF NOT EXISTS page (kind TEXT, row INT, col INT, owner TEXT,
            contested INT DEFAULT 0, dirty INT DEFAULT 1, PRIMARY KEY (kind, row, col));
        CREATE TABLE IF NOT EXISTS piece (kind TEXT, row INT, col INT, dtm_id TEXT,
            PRIMARY KEY (kind, row, col, dtm_id));
        CREATE TABLE IF NOT EXISTS dtm (dtm_id TEXT PRIMARY KEY, priority TEXT);
        CREATE TABLE IF NOT EXISTS added (dtm_id TEXT, kind TEXT, pages INT, contested INT,
            utc TEXT, PRIMARY KEY (dtm_id, kind));
    """)
    return db


def piece_path(kind: str, row: int, col: int, dtm_id: str) -> Path:
    return MRF_DIR / "pieces" / kind / f"{row}_{col}" / f"{dtm_id}.png"


def write_piece(kind, row, col, dtm_id, page: bytes, db) -> None:
    p = piece_path(kind, row, col, dtm_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(page)
    db.execute("INSERT OR REPLACE INTO piece VALUES (?,?,?,?)", (kind, row, col, dtm_id))


# ---------------------------------------------------------------- add

def add(ids: list, force: bool = False) -> None:
    if not ids:
        ids = sorted(p.name for p in (WORK / "tiles").iterdir() if p.is_dir())
    db = connect()
    for kind in LAYERS:
        pages = Pages(kind)
        for dtm_id in ids:
            if not force and db.execute("SELECT 1 FROM added WHERE dtm_id=? AND kind=?",
                                        (dtm_id, kind)).fetchone():
                continue
            t0 = time.time()
            data_path, index = tiles.load_package(dtm_id, kind, WORK)
            db.execute("INSERT OR REPLACE INTO dtm VALUES (?,?)", (dtm_id, json.dumps(index["priority"])))
            n_contested = 0
            with open(data_path, "rb") as f:
                for row, col, off, size in index["tiles"]:
                    f.seek(off)
                    page = f.read(size)
                    hit = db.execute("SELECT owner, contested FROM page WHERE kind=? AND row=? AND col=?",
                                     (kind, row, col)).fetchone()
                    if hit is None or (hit[0] == dtm_id and not hit[1]):
                        # free slot, or our own page from an interrupted earlier add
                        pages.put(0, row, col, page)
                        db.execute("INSERT OR REPLACE INTO page VALUES (?,?,?,?,0,1)", (kind, row, col, dtm_id))
                        continue
                    owner, contested = hit
                    if not contested:
                        # first collision: keep the owner's page as a piece too
                        write_piece(kind, row, col, owner, pages.get(0, row, col), db)
                    write_piece(kind, row, col, dtm_id, page, db)
                    db.execute("UPDATE page SET contested=1, dirty=1 WHERE kind=? AND row=? AND col=?",
                               (kind, row, col))
                    n_contested += 1
            pages.flush()
            db.execute("INSERT OR REPLACE INTO added VALUES (?,?,?,?,?)",
                       (dtm_id, kind, len(index["tiles"]), n_contested,
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
            db.commit()
            print(f"{dtm_id} {kind}: {len(index['tiles'])} pages, {n_contested} contested, "
                  f"{time.time() - t0:.1f} s", flush=True)
        pages.close()
    db.close()


# ---------------------------------------------------------------- resolve

def resolve() -> None:
    db = connect()
    prio = {d: json.loads(p) for d, p in db.execute("SELECT dtm_id, priority FROM dtm")}
    for kind in LAYERS:
        todo = db.execute("SELECT row, col FROM page WHERE kind=? AND contested=1 AND dirty=1",
                          (kind,)).fetchall()
        if not todo:
            continue
        pages = Pages(kind)
        for row, col in todo:
            owners = [d for (d,) in db.execute(
                "SELECT dtm_id FROM piece WHERE kind=? AND row=? AND col=?", (kind, row, col))]
            owners.sort(key=lambda d: prio[d])
            t = np.zeros((TILE, TILE), tiles.DTYPES[kind])
            for d in owners:
                a = tiles.decode(piece_path(kind, row, col, d).read_bytes(), kind)
                m = a != 0
                t[m] = a[m]
            pages.put(0, row, col, tiles.encode(t, kind))
            db.execute("UPDATE page SET owner=? WHERE kind=? AND row=? AND col=?",
                       (owners[-1], kind, row, col))
        pages.close()
        db.commit()
        print(f"{kind}: resolved {len(todo)} contested pages", flush=True)
    db.close()


# ---------------------------------------------------------------- overviews

def _reduce(job):
    """Worker: four child pages (or None) -> one parent page (or None if empty)."""
    kind, children = job
    big = np.zeros((2 * TILE, 2 * TILE), np.float64 if kind == "dem" else np.int64)
    valid = np.zeros((2 * TILE, 2 * TILE), bool)
    for i, page in enumerate(children):
        if page is None:
            continue
        a = tiles.decode(page, kind)
        y, x = (i // 2) * TILE, (i % 2) * TILE
        big[y:y + TILE, x:x + TILE] = a
        valid[y:y + TILE, x:x + TILE] = a != 0
    if not valid.any():
        return None
    s = big.reshape(TILE, 2, TILE, 2).sum(axis=(1, 3))
    n = valid.reshape(TILE, 2, TILE, 2).sum(axis=(1, 3))
    m = n > 0
    if kind == "dem":
        # Float mean, no rounding (the Int16 version needed round-half-even to avoid a
        # per-level upward bias). Each level adds up to DEM_MAX_ERROR of LERC error.
        out = np.zeros((TILE, TILE), np.float64)
        out[m] = s[m] / n[m]
        out = tiles.dem_values(out, valid=m)
    else:
        out = np.zeros((TILE, TILE), np.int64)
        out[m] = np.floor(s[m] / n[m] + 0.5)  # round half up: identical to GDAL's MRF Avg
    return tiles.encode(out, kind)


def overviews(workers: int, batch: int = 1024) -> None:
    # batch bounds memory: 4 child pages of up to ~0.5 MB each per parent
    db = connect()
    with Pool(workers) as pool:
        for kind in LAYERS:
            dirty = {(r, c) for r, c in db.execute(
                "SELECT row, col FROM page WHERE kind=? AND dirty=1", (kind,))}
            if not dirty:
                continue
            pages = Pages(kind)
            t0 = time.time()
            for level in range(1, pages.levels):
                parents = sorted({(r // 2, c // 2) for r, c in dirty})
                for i in range(0, len(parents), batch):
                    chunk = parents[i:i + batch]
                    jobs = [(kind, [pages.get(level - 1, 2 * r + dy, 2 * c + dx)
                                    if 2 * r + dy < pages.rows[level - 1] and 2 * c + dx < pages.cols[level - 1]
                                    else None
                                    for dy in (0, 1) for dx in (0, 1)])
                            for r, c in chunk]
                    for (r, c), page in zip(chunk, pool.imap(_reduce, jobs, chunksize=8)):
                        if page is not None:
                            pages.put(level, r, c, page)
                print(f"{kind}: level {level}: {len(parents)} pages, {time.time() - t0:.0f} s", flush=True)
                dirty = set(parents)
            pages.close()
            db.execute("UPDATE page SET dirty=0 WHERE kind=?", (kind,))
            db.commit()
    db.close()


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
    c.add_argument("--force", action="store_true", help="recreate the MRFs and reset the state")
    a_ = sub.add_parser("add")
    a_.add_argument("dtm_id", nargs="*")
    a_.add_argument("--force", action="store_true", help="re-add packages already added")
    sub.add_parser("resolve")
    o = sub.add_parser("overviews")
    o.add_argument("--workers", type=int, default=len(os.sched_getaffinity(0)))
    sub.add_parser("can")
    pb = sub.add_parser("publish")
    pb.add_argument("dest", type=Path)
    a = p.parse_args()
    if a.cmd == "create":
        create(a.force)
    elif a.cmd == "add":
        add(a.dtm_id, a.force)
    elif a.cmd == "resolve":
        resolve()
    elif a.cmd == "overviews":
        overviews(a.workers)
    elif a.cmd == "can":
        can()
    else:
        publish(a.dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
