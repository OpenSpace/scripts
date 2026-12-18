"""NRP assembly pod entry point: add finished DTMs from S3 into the global MRFs on the PVC,
and move MRFs and assembly state to and from the Globus share.

Environment (set by nrp/assembly.yaml through nrp/assemble.sh):
  S3_BUCKET         bucket the per-DTM Jobs upload to (layout in nrp/task.py)
  HIRISE_WORK       work dir on the PVC; MRFs and assembly.sqlite go in $HIRISE_WORK/mrf
  MODE              add      add finished DTMs, then exit (rerun any time)
                    final    add, then resolve, overviews, can, and publish to the share
                    restore  pull the MRFs and state back from the share (update runs)
  ASSEMBLY_WORKERS  processes for overviews (the pod's CPU limit)
  GCP_ENDPOINT_ID   the pod's own Globus endpoint (GCP sidecar), for final and restore
  GLOBUS_CLIENT_ID, GLOBUS_CLIENT_SECRET   the service account (see nrp/globus_api.py)

Steps, all idempotent (rerun after a crash or when more DTMs have finished):
  1. create the empty MRFs if they do not exist yet
  2. for every DTM with s3://.../done/<id>.json that is not yet added for both layers:
     download its two packages, `assemble.add` them, delete the local copy. Only one DTM's
     packages sit on the PVC at a time, so the PVC holds just the MRFs (and pieces).
  3. final: resolve contested pages, build overviews over changed pages, can the indexes,
     then publish (below).
  4. every mode: write s3://.../todo.txt, the v1 DTMs that are neither added nor done nor
     failed. `nrp/submit.sh NAME todo` runs exactly those.

Share layout ("AMNH OpenSpace Mirror"): /Mars/HiRISE-LS-V2/HiRISE_Ortho.{mrf,ix},
HiRISE_Ortho.ppg.000, .001, ... and HiRISE-LS-V2.webconf; /Mars/HiRISE-LS-DEM-V2/ likewise
(HiRISE_DEM.lrc.NNN); /Mars/HiRISE-assembly-state/ with assembly.sqlite, pieces/ and
published.json (written last: the publish is complete).

The data file is published in parts (nrp/parts.py: Globus reads one big file far too slowly
from the RBD volume). Publish splits it in place, sends only parts that are new or changed
(complete parts never change: the data file is append-only), then joins it back so later
passes see one file again. A new part gets its final name at once (no served webconf names it
yet); a changed part (the old last one, grown) and the .ix and header go up as .new and are
swapped in, so the old .ix stays valid against the data on the share. Old copies go to .old
and are deleted at the end. The generated webconf (one DataFile line per part) is written to
each layer folder: install it on the AHTSE server and reload Apache after each publish.

Overviews are built only in the final pass: every rebuild appends new copies of pages.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "mrf"))
sys.path.insert(0, str(HERE.parent / "per_dtm"))
import s3  # noqa: E402
import parts  # noqa: E402
import assemble as A  # noqa: E402  (reads HIRISE_WORK at import)
import tiles  # noqa: E402
from osgeo import gdal  # noqa: E402

SHARE = os.environ.get("GLOBUS_SHARE", "802c32e2-5831-11ea-971b-021304b0cca7")
# SHARE_SUFFIX (e.g. -TEST) publishes/restores a separate set of folders, state included, so a
# test run never touches the served layers or their update state. The service account needs
# rw permission on the suffixed folders too.
SUFFIX = os.environ.get("SHARE_SUFFIX", "")
SHARE_DIRS = {"ortho": f"/Mars/HiRISE-LS-V2{SUFFIX}/", "dem": f"/Mars/HiRISE-LS-DEM-V2{SUFFIX}/"}
STATE_DIR = f"/Mars/HiRISE-assembly-state{SUFFIX}/"
RESTORE_DIR = Path("/data/restore")  # writable by the GCP sidecar (uid 1000)
# Where the share's /Mars folders appear on the AHTSE server, and its DEM empty tile
SERVER_ROOT = os.environ.get("SERVER_ROOT", "/openspace_data")
EMPTY_TILE = {"dem": "EmptyTile 62 0 /usr/lib64/httpd/webconf/Mars/empty_dem_512_f32.lrc\n"}


def added_ids() -> set:
    if not A.db_path().exists():
        return set()
    with sqlite3.connect(A.db_path()) as db:
        return {d for (d,) in db.execute(
            "SELECT dtm_id FROM added GROUP BY dtm_id HAVING count(*) = ?", (len(A.LAYERS),))}


def s3_ids(prefix: str, sub: str) -> list:
    names = gdal.ReadDir(f"/vsis3/{prefix}/{sub}/") or []
    return sorted(n[:-5] for n in names if n.endswith(".json"))


def usage(path: Path) -> str:
    u = shutil.disk_usage(path)
    return f"{u.used / 1e9:.0f} of {u.total / 1e9:.0f} GB used"


def layer_files(kind: str) -> dict:
    """Local path of each file that crosses Globus, by role (the data file goes as parts)."""
    p = A.mrf_path(kind)
    return {"data": p.with_suffix("." + A.LAYERS[kind]["ext"]), "ix": p.with_suffix(".ix"), "mrf": p}


def webconf(kind: str, part_sizes: list) -> str:
    """The AHTSE mod_mrf configuration for a layer published as parts."""
    d = SHARE_DIRS[kind]
    root = SERVER_ROOT + d
    f = layer_files(kind)
    ds = gdal.Open(str(f["mrf"]))
    w, h = ds.RasterXSize, ds.RasterYSize
    ds = None
    return ("RegExp .*/tile/.*\n"
            f"Size {w} {h} 1 1\n"
            f"PageSize {A.TILE} {A.TILE} 1 1\n"
            + parts.datafile_lines(f["data"].name, part_sizes, root)
            + f"IndexFile {root}{f['ix'].name}\n"
            "CannedIndex On\n"
            "SkippedLevels 1\n"
            + EMPTY_TILE.get(kind, ""))


# ---------------------------------------------------------------- todo list

def write_todo(prefix: str) -> None:
    import process_dtm as P
    skip = added_ids() | set(s3_ids(prefix, "done")) | set(s3_ids(prefix, "failed"))
    todo = [r["dtm_id"] for r in P.v1_rows(P.DEFAULT_INVENTORY) if r["dtm_id"] not in skip]
    f = A.WORK / "todo.txt"
    f.write_text("".join(d + "\n" for d in todo))
    s3.put(f, f"{prefix}/todo.txt")
    print(f"todo: {len(todo)} v1 DTMs not yet added, done or failed -> s3://{prefix}/todo.txt", flush=True)


# ---------------------------------------------------------------- Globus

def globus():
    from globus_api import Globus
    g = Globus()
    gcp = os.environ["GCP_ENDPOINT_ID"]
    print(f"waiting for the GCP sidecar ({gcp}) ...", flush=True)
    g.wait_connected(gcp)
    return g, gcp


def join_all() -> None:
    """Undo an interrupted publish's split, so the local MRFs have one data file again."""
    for kind in A.LAYERS:
        if parts.parts(layer_files(kind)["data"]):
            parts.join(layer_files(kind)["data"], log=lambda m: print(m, flush=True))


def publish() -> None:
    g, gcp = globus()
    for d in list(SHARE_DIRS.values()) + [STATE_DIR]:
        g.mkdir(SHARE, d)
    log = lambda m: print(m, flush=True)  # noqa: E731
    items, swap, files = [], {}, {}
    for kind, d in SHARE_DIRS.items():
        f = layer_files(kind)
        have = g.ls(SHARE, d) or {}
        # The webconf first, while GDAL can still open the header against one data file
        total = f["data"].stat().st_size if f["data"].exists() else None
        if total is None:                        # resuming after a crash inside the split
            ps = parts.parts(f["data"])
            total = int(ps[-1].name[-3:]) * parts.SIZE + ps[-1].stat().st_size
        sizes = [n for _, n in parts.ranges(total)]
        wc = A.MRF_DIR / f"{d.strip('/').split('/')[-1]}.webconf"
        if f["data"].exists():
            wc.write_text(webconf(kind, sizes))
        t = time.time()
        ps = parts.split(f["data"], log=log)
        print(f"publish: split {f['data'].name} into {len(ps)} parts in {time.time() - t:.0f} s", flush=True)
        swap[kind] = []
        for p in ps:
            size = p.stat().st_size
            if have.get(p.name) == size:
                continue                         # complete part already on the share
            if p.name in have:                   # the old last part, grown: swap it in
                items.append((str(p), d + p.name + ".new", False))
                swap[kind].append(p.name)
            else:                                # new part: no served webconf names it yet
                items.append((str(p), d + p.name, False))
        for role in ("ix", "mrf"):
            items.append((str(f[role]), d + f[role].name + ".new", False))
            swap[kind].append(f[role].name)
        items.append((str(wc), d + wc.name, False))
        files[kind] = {p.name: p.stat().st_size for p in ps}
        files[kind].update({f[r].name: f[r].stat().st_size for r in ("ix", "mrf")})
    snap = A.MRF_DIR / "assembly.sqlite.snapshot"   # a consistent copy, whatever runs later
    with sqlite3.connect(A.db_path()) as src, sqlite3.connect(snap) as dst:
        src.backup(dst)
    items.append((str(snap), STATE_DIR + "assembly.sqlite", False))
    if (A.MRF_DIR / "pieces").is_dir():
        items.append((str(A.MRF_DIR / "pieces"), STATE_DIR + "pieces", True))
    print(f"publish: sending {len(items)} items to {SHARE}", flush=True)
    t = time.time()
    task = g.wait(g.transfer(gcp, SHARE, items, "hirise publish"))
    gb = task.get("bytes_transferred", 0) / 1e9
    print(f"publish: {gb:.1f} GB in {time.time() - t:.0f} s ({gb * 1e3 / max(time.time() - t, 1):.0f} MB/s)",
          flush=True)

    old = []
    for kind, d in SHARE_DIRS.items():
        have = g.ls(SHARE, d) or {}
        for name in swap[kind]:                  # data parts, then .ix, then header
            if name in have:
                if name + ".old" in have:
                    g.wait(g.delete(SHARE, [d + name + ".old"]))
                g.rename(SHARE, d + name, d + name + ".old")
                old.append(d + name + ".old")
            g.rename(SHARE, d + name + ".new", d + name)
            print(f"publish: {d}{name} in place", flush=True)
    if old:
        g.wait(g.delete(SHARE, old))

    manifest = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "dtms": len(added_ids()),
                "part_size": parts.SIZE, "overlap": parts.OVERLAP, "files": files}
    mf = A.MRF_DIR / "published.json"
    mf.write_text(json.dumps(manifest, indent=1))
    g.wait(g.transfer(gcp, SHARE, [(str(mf), STATE_DIR + "published.json", False)], "hirise published"))
    snap.unlink()
    join_all()
    print(f"publish complete: {manifest}", flush=True)
    for d in SHARE_DIRS.values():
        name = d.strip('/').split('/')[-1]
        print(f"NEXT: install {d}{name}.webconf on the AHTSE server and reload Apache", flush=True)


def restore() -> None:
    if A.db_path().exists():
        print(f"{A.db_path()} exists: MRFs already here, nothing to restore", flush=True)
        return
    g, gcp = globus()
    if "published.json" not in (g.ls(SHARE, STATE_DIR) or {}):
        raise SystemExit(f"{STATE_DIR}published.json not on the share: no complete publish to restore")
    items = []
    for kind, d in SHARE_DIRS.items():
        f = layer_files(kind)
        have = g.ls(SHARE, d) or {}
        names = [f["ix"].name, f["mrf"].name]
        ps = sorted(n for n in have if n.startswith(f["data"].name + ".") and n[-3:].isdigit())
        names += ps or [f["data"].name]          # parts, or one data file (older publishes)
        for name in names:
            items.append((d + name, str(RESTORE_DIR / A.LAYERS[kind]["name"] / name), False))
    items.append((STATE_DIR + "assembly.sqlite", str(RESTORE_DIR / "assembly.sqlite"), False))
    if "pieces" in (g.ls(SHARE, STATE_DIR) or {}):
        items.append((STATE_DIR + "pieces", str(RESTORE_DIR / "pieces"), True))
    print(f"restore: pulling {len(items)} items from {SHARE}", flush=True)
    g.wait(g.transfer(SHARE, gcp, items, "hirise restore"))

    for kind in A.LAYERS:
        dst = A.mrf_path(kind).parent
        dst.mkdir(parents=True, exist_ok=True)
        for f in (RESTORE_DIR / A.LAYERS[kind]["name"]).iterdir():
            shutil.move(str(f), dst / f.name)
        parts.join(layer_files(kind)["data"], log=lambda m: print(m, flush=True))
        ix, idx = layer_files(kind)["ix"], A.mrf_path(kind).with_suffix(".idx")
        subprocess.run([str(A.BIN / "can"), "-u", str(ix), str(idx)], check=True)  # sparse, as before
    if (RESTORE_DIR / "pieces").is_dir():
        shutil.move(str(RESTORE_DIR / "pieces"), A.MRF_DIR / "pieces")
    shutil.move(str(RESTORE_DIR / "assembly.sqlite"), A.db_path())  # last: marks the restore done
    print(f"restore complete: {len(added_ids())} DTMs in the MRFs; {usage(A.WORK)}", flush=True)


# ---------------------------------------------------------------- main

def main() -> int:
    bucket = os.environ["S3_BUCKET"]
    mode = os.environ.get("MODE", "add")
    workers = int(os.environ.get("ASSEMBLY_WORKERS", "4"))
    prefix = f"{bucket}/hirise"
    s3.configure(inside=os.environ.get("S3_INSIDE", "1") == "1")
    gdal.SetConfigOption("GDAL_CACHEMAX", os.environ.get("GDAL_CACHEMAX", "512"))
    print(f"mode {mode}; work {A.WORK}, MRFs {A.MRF_DIR}; {usage(A.WORK.parent)}", flush=True)

    if mode == "restore":
        restore()
        write_todo(prefix)
        return 0

    join_all()  # a publish killed after its split leaves parts: GDAL needs one data file
    A.create()  # no-op when the MRFs exist

    todo = [d for d in s3_ids(prefix, "done") if d not in added_ids()]
    print(f"{len(todo)} finished DTMs to add", flush=True)
    t0 = time.time()
    threads = int(os.environ.get("S3_THREADS", "8"))

    def fetch(dtm_id):
        # One S3 connection gives ~5 MB/s, so fetch on several at once (s3.get_dir).
        t = time.time()
        n = s3.get_dir(f"{prefix}/tiles/{dtm_id}", A.WORK / "tiles" / dtm_id, threads=threads)
        missing = [p.name for kind in A.LAYERS for p in tiles.package_paths(dtm_id, kind, A.WORK)
                   if not p.exists()]
        if missing:
            raise IOError(f"{dtm_id}: missing from s3://{prefix}/tiles/: {missing}")
        return n, time.time() - t

    # Download the next DTM while this one is added: add is local disk + CPU, fetch is network.
    with ThreadPoolExecutor(1) as pool:
        nxt = pool.submit(fetch, todo[0]) if todo else None
        for i, dtm_id in enumerate(todo, 1):
            tw = time.time()
            n, dt = nxt.result()
            wait = time.time() - tw
            nxt = pool.submit(fetch, todo[i]) if i < len(todo) else None
            print(f"{dtm_id} fetch: {n / 1e6:.0f} MB in {dt:.0f} s ({n / 1e6 / max(dt, 0.1):.0f} MB/s), "
                  f"waited {wait:.0f} s", flush=True)
            A.add([dtm_id])
            shutil.rmtree(A.WORK / "tiles" / dtm_id, ignore_errors=True)
            if i % 25 == 0 or i == len(todo):
                print(f"added {i}/{len(todo)} in {time.time() - t0:.0f} s; {usage(A.WORK)}", flush=True)

    if mode == "final":
        for name, step in (("resolve", A.resolve), ("overviews", lambda: A.overviews(workers)),
                           ("can", A.can), ("publish", publish)):
            t = time.time()
            print(f"{name} ...", flush=True)
            step()
            print(f"{name} done in {time.time() - t:.0f} s; {usage(A.WORK)}", flush=True)
    write_todo(prefix)
    print("assembly pass complete", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
