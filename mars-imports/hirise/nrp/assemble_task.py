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

Share layout ("AMNH OpenSpace Mirror"): /Mars/HiRISE-LS-V2/HiRISE_Ortho.{mrf,ppg,ix},
/Mars/HiRISE-LS-DEM-V2/HiRISE_DEM.{mrf,lrc,ix}, and /Mars/HiRISE-assembly-state/ with
assembly.sqlite, pieces/ and published.json (written last: the publish is complete).

Publish sends everything under .new names, then swaps per layer: data file first, then the
.ix, then the header. The data file is append-only and a restored one is a byte copy of the
share's, so the old .ix stays valid against the new data file: the served layer is never
inconsistent. Old copies go to .old and are deleted at the end.

Overviews are built only in the final pass: every rebuild appends new copies of pages.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "mrf"))
sys.path.insert(0, str(HERE.parent / "per_dtm"))
import s3  # noqa: E402
import assemble as A  # noqa: E402  (reads HIRISE_WORK at import)
import tiles  # noqa: E402
from osgeo import gdal  # noqa: E402

SHARE = os.environ.get("GLOBUS_SHARE", "802c32e2-5831-11ea-971b-021304b0cca7")
SHARE_DIRS = {"ortho": "/Mars/HiRISE-LS-V2/", "dem": "/Mars/HiRISE-LS-DEM-V2/"}
STATE_DIR = "/Mars/HiRISE-assembly-state/"
RESTORE_DIR = Path("/data/restore")  # writable by the GCP sidecar (uid 1000)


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
    """Local path of each file that crosses Globus, by role."""
    p = A.mrf_path(kind)
    return {"data": p.with_suffix("." + A.LAYERS[kind]["ext"]), "ix": p.with_suffix(".ix"), "mrf": p}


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


def publish() -> None:
    g, gcp = globus()
    for d in list(SHARE_DIRS.values()) + [STATE_DIR]:
        g.mkdir(SHARE, d)
    items = []
    for kind, d in SHARE_DIRS.items():
        for f in layer_files(kind).values():
            items.append((str(f), d + f.name + ".new", False))
    snap = A.MRF_DIR / "assembly.sqlite.snapshot"   # a consistent copy, whatever runs later
    with sqlite3.connect(A.db_path()) as src, sqlite3.connect(snap) as dst:
        src.backup(dst)
    items.append((str(snap), STATE_DIR + "assembly.sqlite", False))
    if (A.MRF_DIR / "pieces").is_dir():
        items.append((str(A.MRF_DIR / "pieces"), STATE_DIR + "pieces", True))
    print(f"publish: sending {len(items)} items to {SHARE}", flush=True)
    g.wait(g.transfer(gcp, SHARE, items, "hirise publish"))

    old = []
    for kind, d in SHARE_DIRS.items():
        have = g.ls(SHARE, d) or {}
        for role in ("data", "ix", "mrf"):   # this order keeps the served layer consistent
            name = layer_files(kind)[role].name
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
                "files": {kind: {f.name: f.stat().st_size for f in layer_files(kind).values()}
                          for kind in SHARE_DIRS}}
    mf = A.MRF_DIR / "published.json"
    mf.write_text(json.dumps(manifest, indent=1))
    g.wait(g.transfer(gcp, SHARE, [(str(mf), STATE_DIR + "published.json", False)], "hirise published"))
    snap.unlink()
    print(f"publish complete: {manifest}", flush=True)


def restore() -> None:
    if A.db_path().exists():
        print(f"{A.db_path()} exists: MRFs already here, nothing to restore", flush=True)
        return
    g, gcp = globus()
    if "published.json" not in (g.ls(SHARE, STATE_DIR) or {}):
        raise SystemExit(f"{STATE_DIR}published.json not on the share: no complete publish to restore")
    items = []
    for kind, d in SHARE_DIRS.items():
        for f in layer_files(kind).values():
            items.append((d + f.name, str(RESTORE_DIR / A.LAYERS[kind]["name"] / f.name), False))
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

    A.create()  # no-op when the MRFs exist

    todo = [d for d in s3_ids(prefix, "done") if d not in added_ids()]
    print(f"{len(todo)} finished DTMs to add", flush=True)
    t0 = time.time()
    for i, dtm_id in enumerate(todo, 1):
        for kind in A.LAYERS:
            for local in tiles.package_paths(dtm_id, kind, A.WORK):
                s3.get(f"{prefix}/tiles/{dtm_id}/{local.name}", local)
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
