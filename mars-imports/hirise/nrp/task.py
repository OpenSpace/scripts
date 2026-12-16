"""NRP pod entry point: process one DTM and upload its outputs to S3.

Environment (set by nrp/job.yaml):
  JOB_COMPLETION_INDEX  set by Kubernetes for Indexed Jobs
  INDEX_OFFSET          added to it, so one Job can cover any slice of the v1 list (default 0)
  S3_BUCKET             bucket for all outputs
  KEEP_COGS             1 = also upload the full-precision COGs (rover sites, tests)
  HIRISE_WORK           scratch dir (an emptyDir volume)

S3 layout, under s3://$S3_BUCKET/hirise/:
  tiles/<dtm_id>/<dtm_id>_{dem,ortho}.tiles[.json]   tile packages for mrf/assemble.py
  sidecar/<dtm_id>.json                              the per-DTM sidecar
  cog/<dtm_id>/<dtm_id>_{dem,ortho}.tif              only with KEEP_COGS=1
  done/<dtm_id>.json      written last; its presence means everything above is complete
  failed/<dtm_id>.json    the sidecar of a DTM whose checks found problems (not retried)

Exit 0 when done, already done, or failed checks (deterministic, retrying cannot help);
exit 1 on errors such as network failures, so the Job retries the index.
"""

import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "per_dtm"))
sys.path.insert(0, str(HERE))
import process_dtm as P  # noqa: E402
import s3  # noqa: E402
from osgeo import gdal  # noqa: E402


def main() -> int:
    bucket = os.environ["S3_BUCKET"]
    index = int(os.environ["JOB_COMPLETION_INDEX"]) + int(os.environ.get("INDEX_OFFSET", 0))
    keep_cogs = os.environ.get("KEEP_COGS") == "1"
    work = Path(os.environ.get("HIRISE_WORK", "/work"))
    s3.configure(inside=os.environ.get("S3_INSIDE", "1") == "1")
    gdal.SetConfigOption("GDAL_CACHEMAX", os.environ.get("GDAL_CACHEMAX", "1024"))
    gdal.SetConfigOption("OPJ_NUM_THREADS", str(P.THREADS))
    gdal.SetConfigOption("GDAL_NUM_THREADS", str(P.THREADS))
    P.configure_gdal(gdal)

    row = P.find_row(P.DEFAULT_INVENTORY, index=index)
    dtm_id = row["dtm_id"]
    prefix = f"{bucket}/hirise"
    print(f"index {index}: {dtm_id}, {P.THREADS} threads", flush=True)
    if s3.exists(f"{prefix}/done/{dtm_id}.json"):
        print(f"{dtm_id}: already done", flush=True)
        return 0

    side = P.process(row, work, keep_raw=False, force=True)
    t0 = time.time()
    if side["problems"]:
        sc = work / "cog" / dtm_id / f"{dtm_id}.json"
        s3.put(sc, f"{prefix}/failed/{dtm_id}.json")
        print(f"{dtm_id}: checks failed, recorded under failed/: {side['problems']}", flush=True)
        return 0

    sent = 0
    for f in sorted((work / "tiles" / dtm_id).iterdir()):
        sent += s3.put(f, f"{prefix}/tiles/{dtm_id}/{f.name}")
    if keep_cogs:
        for kind in ("dem", "ortho"):
            f = work / "cog" / dtm_id / f"{dtm_id}_{kind}.tif"
            sent += s3.put(f, f"{prefix}/cog/{dtm_id}/{f.name}")
    sc = work / "cog" / dtm_id / f"{dtm_id}.json"
    side["upload"] = {"bytes": sent, "seconds": round(time.time() - t0, 1), "cogs_kept": keep_cogs,
                      "node": os.environ.get("NODE_NAME", "")}
    sc.write_text(json.dumps(side, indent=1))
    s3.put(sc, f"{prefix}/sidecar/{dtm_id}.json")
    s3.put(sc, f"{prefix}/done/{dtm_id}.json")
    print(f"{dtm_id}: uploaded {sent / 1e6:.0f} MB in {side['upload']['seconds']} s", flush=True)
    shutil.rmtree(work / "cog" / dtm_id, ignore_errors=True)
    shutil.rmtree(work / "tiles" / dtm_id, ignore_errors=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # anything here is worth a retry
        print(f"ERROR: {e!r}", flush=True)
        sys.exit(1)
