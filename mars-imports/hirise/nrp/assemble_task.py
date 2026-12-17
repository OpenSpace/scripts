"""NRP assembly pod entry point: add finished DTMs from S3 into the global MRFs on the PVC.

Environment (set by nrp/assembly.yaml):
  S3_BUCKET         bucket the per-DTM Jobs upload to (layout in nrp/task.py)
  HIRISE_WORK       work dir on the PVC; MRFs and assembly.sqlite go in $HIRISE_WORK/mrf
  FINAL             1 = after adding, run resolve, overviews and can (do this once, at the end)
  ASSEMBLY_WORKERS  processes for overviews (the pod's CPU limit)

Steps, all idempotent (rerun after a crash or when more DTMs have finished):
  1. create the empty MRFs if they do not exist yet
  2. for every DTM with s3://.../done/<id>.json that is not yet added for both layers:
     download its two packages, `assemble.add` them, delete the local copy. Only one DTM's
     packages sit on the PVC at a time, so the PVC holds just the MRFs (and pieces).
  3. FINAL=1: resolve contested pages, build overviews over changed pages, can the indexes.
Overviews are built only in the final pass: every rebuild appends new copies of pages.
"""

import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "mrf"))
import s3  # noqa: E402
import assemble as A  # noqa: E402  (reads HIRISE_WORK at import)
import tiles  # noqa: E402
from osgeo import gdal  # noqa: E402


def added_ids() -> set:
    if not A.db_path().exists():
        return set()
    with sqlite3.connect(A.db_path()) as db:
        return {d for (d,) in db.execute(
            "SELECT dtm_id FROM added GROUP BY dtm_id HAVING count(*) = ?", (len(A.LAYERS),))}


def done_ids(prefix: str) -> list:
    names = gdal.ReadDir(f"/vsis3/{prefix}/done/") or []
    return sorted(n[:-5] for n in names if n.endswith(".json"))


def usage(path: Path) -> str:
    u = shutil.disk_usage(path)
    return f"{u.used / 1e9:.0f} of {u.total / 1e9:.0f} GB used"


def main() -> int:
    bucket = os.environ["S3_BUCKET"]
    final = os.environ.get("FINAL") == "1"
    workers = int(os.environ.get("ASSEMBLY_WORKERS", "4"))
    prefix = f"{bucket}/hirise"
    s3.configure(inside=os.environ.get("S3_INSIDE", "1") == "1")
    gdal.SetConfigOption("GDAL_CACHEMAX", os.environ.get("GDAL_CACHEMAX", "512"))
    print(f"work {A.WORK}, MRFs {A.MRF_DIR}; {usage(A.WORK.parent)}", flush=True)

    A.create()  # no-op when the MRFs exist

    todo = [d for d in done_ids(prefix) if d not in added_ids()]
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

    if final:
        for name, step in (("resolve", A.resolve), ("overviews", lambda: A.overviews(workers)),
                           ("can", A.can)):
            t = time.time()
            print(f"{name} ...", flush=True)
            step()
            print(f"{name} done in {time.time() - t:.0f} s; {usage(A.WORK)}", flush=True)
    print("assembly pass complete", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
