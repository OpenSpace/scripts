"""NRP pod entry point: process one DTM and upload its outputs to S3.

Environment (set by nrp/job.yaml):
  JOB_COMPLETION_INDEX  set by Kubernetes for Indexed Jobs
  INDEX_OFFSET          added to it, so one Job can cover any slice of the v1 list (default 0)
  TODO_KEY              instead: S3 key (under the bucket) of a DTM id list frozen by
                        nrp/todo.py; the pod runs line JOB_COMPLETION_INDEX of it
  S3_BUCKET             bucket for all outputs
  KEEP_COGS             1 = also upload the full-precision COGs (rover sites, tests)
  HIRISE_WORK           scratch dir (an emptyDir volume)

S3 layout, under s3://$S3_BUCKET/hirise/:
  tiles/<dtm_id>/<dtm_id>_{dem,ortho}.tiles[.json]   tile packages for mrf/assemble.py
  sidecar/<dtm_id>.json                              the per-DTM sidecar
  cog/<dtm_id>/<dtm_id>_{dem,ortho}.tif              only with KEEP_COGS=1
  done/<dtm_id>.json      written last; its presence means everything above is complete
  failed/<dtm_id>.json    the sidecar of a DTM whose checks found problems (not retried)
  attempts/<job>/<pod>.json   one per pod attempt, written at start (node, index, start) and
                          updated at the end (outcome, error). A marker left without an end
                          is an attempt that was killed: evicted, OOM-killed or node lost.
                          nrp/nodes_log.py builds the node list from these.

Exit 0 when done, already done, or failed checks (deterministic, retrying cannot help);
exit 1 on errors such as network failures, so the Job retries the index.
"""

import json
import os
import resource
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


def cgroup() -> dict:
    """Container totals from cgroup v2 (what Kubernetes enforces), where readable."""
    out = {}
    try:
        for line in open("/sys/fs/cgroup/cpu.stat"):
            k, v = line.split()
            if k == "usage_usec":
                out["cpu_s"] = int(v) / 1e6
        out["mem_peak_bytes"] = int(open("/sys/fs/cgroup/memory.peak").read())
    except (OSError, ValueError):
        pass
    return out


def resources(t_start: float, cg0: dict) -> dict:
    """CPU and memory use for the run summary (nrp/report.py) and NRP's usage rules."""
    wall = time.time() - t_start
    me, kids = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    cg = cgroup()
    cpu = cg["cpu_s"] - cg0.get("cpu_s", 0) if "cpu_s" in cg else \
        me.ru_utime + me.ru_stime + kids.ru_utime + kids.ru_stime
    return {"wall_s": round(wall, 1), "cpu_s": round(cpu, 1), "mean_cores": round(cpu / wall, 2),
            "cpu_request": P.THREADS, "peak_rss_bytes": max(me.ru_maxrss, kids.ru_maxrss) * 1024,
            "cgroup_mem_peak_bytes": cg.get("mem_peak_bytes"),
            "source": "cgroup" if "cpu_s" in cg else "rusage"}


ATTEMPT = {}  # this pod's attempt marker, re-uploaded whenever it changes


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def attempt(**fields) -> None:
    """Update and upload this pod's attempt marker. Never fails the task."""
    ATTEMPT.update(fields)
    try:
        f = Path(os.environ.get("HIRISE_WORK", "/work")) / "attempt.json"
        f.write_text(json.dumps(ATTEMPT, indent=1))
        s3.put(f, f"{os.environ['S3_BUCKET']}/hirise/attempts/{ATTEMPT['job']}/{ATTEMPT['pod']}.json")
    except Exception as e:  # noqa: BLE001
        print(f"attempt marker not written: {e!r}", flush=True)


def main() -> int:
    t_start, cg0 = time.time(), cgroup()
    bucket = os.environ["S3_BUCKET"]
    index = int(os.environ["JOB_COMPLETION_INDEX"]) + int(os.environ.get("INDEX_OFFSET", 0))
    s3.configure(inside=os.environ.get("S3_INSIDE", "1") == "1")
    ATTEMPT.update(job=os.environ.get("JOB_NAME", "unknown"), pod=os.environ.get("POD_NAME", f"index-{index}"),
                   index=int(os.environ["JOB_COMPLETION_INDEX"]), node=os.environ.get("NODE_NAME", ""),
                   start=now())
    attempt()
    todo_key = os.environ.get("TODO_KEY", "")
    keep_cogs = os.environ.get("KEEP_COGS") == "1"
    work = Path(os.environ.get("HIRISE_WORK", "/work"))
    gdal.SetConfigOption("GDAL_CACHEMAX", os.environ.get("GDAL_CACHEMAX", "1024"))
    gdal.SetConfigOption("OPJ_NUM_THREADS", str(P.THREADS))
    gdal.SetConfigOption("GDAL_NUM_THREADS", str(P.THREADS))
    P.configure_gdal(gdal)

    if todo_key:
        s3.get(f"{bucket}/{todo_key}", work / "todo.txt")
        ids = (work / "todo.txt").read_text().split()
        row = P.find_row(P.DEFAULT_INVENTORY, dtm_id=ids[index])
    else:
        row = P.find_row(P.DEFAULT_INVENTORY, index=index)
    dtm_id = row["dtm_id"]
    prefix = f"{bucket}/hirise"
    print(f"index {index}: {dtm_id}, {P.THREADS} threads", flush=True)
    attempt(dtm_id=dtm_id)
    if s3.exists(f"{prefix}/done/{dtm_id}.json"):
        print(f"{dtm_id}: already done", flush=True)
        attempt(outcome="already_done", end=now())
        return 0

    side = P.process(row, work, keep_raw=False, force=True)
    t0 = time.time()
    if side["problems"]:
        sc = work / "cog" / dtm_id / f"{dtm_id}.json"
        s3.put(sc, f"{prefix}/failed/{dtm_id}.json")
        print(f"{dtm_id}: checks failed, recorded under failed/: {side['problems']}", flush=True)
        attempt(outcome="checks_failed", end=now())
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
    side["resources"] = resources(t_start, cg0)
    sc.write_text(json.dumps(side, indent=1))
    s3.put(sc, f"{prefix}/sidecar/{dtm_id}.json")
    s3.put(sc, f"{prefix}/done/{dtm_id}.json")
    print(f"{dtm_id}: uploaded {sent / 1e6:.0f} MB in {side['upload']['seconds']} s", flush=True)
    shutil.rmtree(work / "cog" / dtm_id, ignore_errors=True)
    shutil.rmtree(work / "tiles" / dtm_id, ignore_errors=True)
    attempt(outcome="succeeded", end=now(), wall_s=side["resources"]["wall_s"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # anything here is worth a retry
        print(f"ERROR: {e!r}", flush=True)
        if ATTEMPT:
            attempt(outcome="error", error=repr(e)[:500], end=now())
        sys.exit(1)
