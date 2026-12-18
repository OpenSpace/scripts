"""Summarize per-DTM NRP Jobs: what finished, what failed and why, how long each phase took,
download speeds, and CPU/memory use against the Job's requests and NRP's usage rules.

  AWS_PROFILE=nrp S3_BUCKET=... /usr/bin/python3 nrp/report.py JOB [JOB ...] [--csv out.csv]

Sources: kubectl (Job spec and pods: attempts, exit reasons such as OOMKilled, nodes) and
the S3 sidecars (timing_s, upload, resources). Pods disappear with the Job's TTL (7 days),
the sidecars stay. CPU/memory come from the sidecar's `resources` (nrp/task.py, cgroup
totals); DTMs run before that was added show "-".

NRP rules checked (nrp.ai docs): mean CPU 20-200 % of the request, memory 20-150 % of the
request (our limit = request, so over 100 % is an OOM kill, reported separately).
"""

import argparse
import csv
import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import s3  # noqa: E402
from osgeo import gdal  # noqa: E402

NS = os.environ.get("NS", "amnh-openspace-hub")
INVENTORY = HERE.parent / "data" / "inventory.csv"
GI = 1024 ** 3


def kubectl_json(*args):
    r = subprocess.run(["kubectl", "-n", NS, *args, "-o", "json"], capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 else None


def quantity(q: str) -> float:
    """Kubernetes quantity -> number (cores or bytes)."""
    units = {"m": 1e-3, "Ki": 1024, "Mi": 1024 ** 2, "Gi": GI, "Ti": 1024 ** 4, "k": 1e3, "M": 1e6, "G": 1e9}
    for u in sorted(units, key=len, reverse=True):
        if q.endswith(u):
            return float(q[:-len(u)]) * units[u]
    return float(q)


def read_json(key: str):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "x.json"
        try:
            s3.get(key, f)
        except IOError:
            return None
        return json.loads(f.read_text())


def job_dtms(job: dict, prefix: str, inv: dict, v1: list) -> list:
    """The DTM id for each completion index of the Job."""
    env = {e["name"]: e.get("value", "") for e in job["spec"]["template"]["spec"]["containers"][0].get("env", [])}
    n = job["spec"]["completions"]
    if env.get("TODO_KEY"):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "todo.txt"
            s3.get(f"{prefix.split('/')[0]}/{env['TODO_KEY']}", f)
            return f.read_text().split()[:n]
    off = int(env.get("INDEX_OFFSET") or 0)
    return [v1[off + i] for i in range(n)]


def pct(x, lo, hi):
    return "-" if x is None else f"{x:.0f}%" + ("" if lo <= x <= hi else " !")


def stats(xs, fmt="{:.0f}"):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return "-"
    p90 = xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]
    return (f"median {fmt.format(statistics.median(xs))}, p90 {fmt.format(p90)}, "
            f"min {fmt.format(xs[0])}, max {fmt.format(xs[-1])} (n={len(xs)})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", nargs="+")
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    prefix = f"{os.environ['S3_BUCKET']}/hirise"
    s3.configure(inside=os.environ.get("S3_INSIDE") == "1")

    with open(INVENTORY, newline="") as f:
        rows = list(csv.DictReader(f))
    inv = {r["dtm_id"]: r for r in rows}
    v1 = [r["dtm_id"] for r in rows if r["projection"] == "EQUIRECTANGULAR" and r["chosen_ortho_url"]]
    done = {n[:-5] for n in (gdal.ReadDir(f"/vsis3/{prefix}/done/") or []) if n.endswith(".json")}
    failed = {n[:-5] for n in (gdal.ReadDir(f"/vsis3/{prefix}/failed/") or []) if n.endswith(".json")}

    table = []
    for name in a.jobs:
        job = kubectl_json("get", "job", name)
        if job is None:
            print(f"{name}: no such Job (deleted, or past its TTL)")
            continue
        req = job["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]
        cpu_req, mem_req = quantity(req["cpu"]), quantity(req["memory"])
        st = job.get("status", {})
        print(f"== {name}: {job['spec']['completions']} DTMs, parallelism {job['spec'].get('parallelism')}; "
              f"succeeded {st.get('succeeded', 0)}, failed pods {st.get('failed', 0)}, active {st.get('active', 0)}; "
              f"request {cpu_req:g} CPU / {mem_req / GI:g} Gi")
        pods = (kubectl_json("get", "pods", "-l", f"job-name={name}") or {"items": []})["items"]
        by_index = {}
        for p in pods:
            i = int(p["metadata"]["annotations"].get("batch.kubernetes.io/job-completion-index", -1))
            cs = (p["status"].get("containerStatuses") or [{}])[0]
            term = cs.get("state", {}).get("terminated") or cs.get("lastState", {}).get("terminated") or {}
            by_index.setdefault(i, []).append({"phase": p["status"].get("phase"), "reason": term.get("reason"),
                                               "exit": term.get("exitCode"), "node": p["spec"].get("nodeName")})
        for i, dtm in enumerate(job_dtms(job, prefix, inv, v1)):
            tries = by_index.get(i, [])
            row = {"job": name, "index": i, "dtm_id": dtm, "attempts": len(tries),
                   "reasons": " ".join(sorted({t["reason"] for t in tries if t["reason"] and t["reason"] != "Completed"})),
                   "status": "done" if dtm in done else "failed-checks" if dtm in failed else
                             "running" if any(t["phase"] in ("Running", "Pending") for t in tries) else
                             "error" if tries else "not started"}
            side = read_json(f"{prefix}/sidecar/{dtm}.json") if dtm in done else None
            if dtm in failed:
                side = read_json(f"{prefix}/failed/{dtm}.json")
                row["problems"] = "; ".join(map(str, (side or {}).get("problems", [])))[:200]
            if side:
                t, up, res = side.get("timing_s", {}), side.get("upload", {}), side.get("resources", {})
                r = inv.get(dtm, {})
                dl_bytes = float(r.get("dtm_bytes") or 0) + float(r.get("chosen_ortho_bytes") or 0)
                row.update({k: t.get(k) for k in ("download", "dem_warp", "ortho_warp", "packages", "total")})
                row["upload_s"] = up.get("seconds")
                row["download_MBps"] = round(dl_bytes / 1e6 / t["download"], 1) if t.get("download") else None
                row["ortho_MB"] = round(float(r.get("chosen_ortho_bytes") or 0) / 1e6)
                row["node"] = up.get("node")
                if res:
                    row["cpu_pct"] = round(100 * res["mean_cores"] / cpu_req)
                    peak = res.get("cgroup_mem_peak_bytes") or res.get("peak_rss_bytes")
                    row["mem_pct"] = round(100 * peak / mem_req) if peak else None
            table.append(row)

        mine = [r for r in table if r["job"] == name]
        counts = {}
        for r in mine:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        print("   " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        retried = [r for r in mine if r["attempts"] > 1]
        oom = [r for r in mine if "OOMKilled" in r["reasons"]]
        print(f"   retried {len(retried)}; OOM-killed {len(oom)}"
              + (": " + ", ".join(f"{r['dtm_id']} ({r['attempts']}x)" for r in oom) if oom else ""))
        for r in mine:
            if r["status"] in ("error", "failed-checks"):
                print(f"   {r['status']}: [{r['index']}] {r['dtm_id']} {r['reasons']} {r.get('problems', '')}")
        ok = [r for r in mine if r["status"] == "done"]
        if ok:
            print("   seconds per phase:")
            for k in ("download", "dem_warp", "ortho_warp", "packages", "upload_s", "total"):
                print(f"     {k:10} {stats([r.get(k) for r in ok])}")
            print(f"   download MB/s {stats([r.get('download_MBps') for r in ok], '{:.1f}')}")
            cpu = [r.get("cpu_pct") for r in ok]
            mem = [r.get("mem_pct") for r in ok]
            print(f"   CPU % of request {stats(cpu)}   (NRP: 20-200 %)")
            print(f"   memory peak % of request {stats(mem)}   (NRP: 20-150 %; >100 % = OOM)")
            flag = [r for r in ok if (r.get("cpu_pct") is not None and not 20 <= r["cpu_pct"] <= 200)
                    or (r.get("mem_pct") is not None and not 20 <= r["mem_pct"] <= 100)]
            for r in flag:
                print(f"   outside the rules: {r['dtm_id']} CPU {pct(r.get('cpu_pct'), 20, 200)}, "
                      f"memory {pct(r.get('mem_pct'), 20, 100)}, ortho {r['ortho_MB']} MB")
            slow = sorted(ok, key=lambda r: -(r.get("total") or 0))[:3]
            print("   slowest: " + ", ".join(f"{r['dtm_id']} {r.get('total')} s ({r['ortho_MB']} MB ortho, "
                                             f"{r.get('node')})" for r in slow))
            nodes = {}
            for r in ok:
                nodes.setdefault(r.get("node"), []).append(r.get("total") or 0)
            print("   nodes: " + ", ".join(f"{n} {len(v)}x median {statistics.median(v):.0f} s"
                                         for n, v in sorted(nodes.items(), key=lambda x: -len(x[1]))))

    if a.csv and table:
        keys = list(dict.fromkeys(k for r in table for k in r))
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, keys)
            w.writeheader()
            w.writerows(table)
        print(f"wrote {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
