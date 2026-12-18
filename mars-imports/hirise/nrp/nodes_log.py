"""List every NRP node our pods ran on (for a map at the end of the run). Run any time,
from anywhere: everything it needs is kept in S3, so nothing has to watch the Jobs.

  AWS_PROFILE=nrp S3_BUCKET=amnh-hirise /usr/bin/python3 nrp/nodes_log.py [--no-live]

Sources, merged into data/nodes/ (git-ignored):
  1. s3://.../hirise/attempts/<job>/<pod>.json: one marker per pod attempt (nrp/task.py
     writes it at start, updates it at the end). A marker with no end, for a pod that is
     no longer running, is an attempt that was killed (evicted, OOM-killed, node lost).
  2. s3://.../hirise/done/<dtm>.json: the node of each finished DTM. Covers DTMs run before
     the markers existed (the pilot); their failed attempts are not in S3.
  3. kubectl, unless --no-live: pods and events still in the cluster, which adds the
     pilot's evictions while they last and tells running pods from killed ones.
  4. the rows already in pod_attempts.csv (earlier runs of this script are never lost).

  pod_attempts.csv  one row per attempt: pod, job, index, dtm, node, outcome, reason, start, end
  nodes.csv         one row per node: institution, ROR id, region, zone, site, network,
                    first/last seen, attempts, succeeded, failed (labels via kubectl)
Node locations for the map: the ROR registry (https://ror.org) by the ror_id column.
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import s3  # noqa: E402
from osgeo import gdal  # noqa: E402

NS = "amnh-openspace-hub"
APPS = ("hirise-per-dtm", "hirise-assembly")
OUT = HERE.parent / "data" / "nodes"
ATTEMPTS, NODES = OUT / "pod_attempts.csv", OUT / "nodes.csv"
A_COLS = ["pod", "job", "index", "dtm_id", "node", "outcome", "reason", "start", "end", "source"]
N_COLS = ["node", "institution", "ror_id", "region", "zone", "site", "network_mbps", "gpu_class",
          "first_seen", "last_seen", "attempts", "succeeded", "failed"]
LABELS = {"institution": "nautilus.io/Institution", "ror_id": "nautilus.io/RORInstitutionID",
          "region": "topology.kubernetes.io/region", "zone": "topology.kubernetes.io/zone",
          "site": "netbox.io/site", "network_mbps": "nautilus.io/network",
          "gpu_class": "nautilus.io/gpu-class"}
FINAL = ("succeeded", "already_done", "checks_failed", "error", "failed", "evicted", "killed")
BAD = ("error", "failed", "evicted", "killed")


def iso(t) -> str:
    """Any timestamp (ISO string or epoch seconds) -> YYYY-MM-DDTHH:MM:SSZ."""
    if t in (None, ""):
        return ""
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return t[:19] + "Z" if len(t) >= 19 else t


def kubectl(*args):
    try:
        r = subprocess.run(["kubectl", *args, "-o", "json"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return json.loads(r.stdout) if r.returncode == 0 else None


def read_json(key: str):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "x.json"
        try:
            s3.get(key, f)
        except IOError:
            return None
        return json.loads(f.read_text())


def read_csv(path: Path, key: str) -> dict:
    if not path.exists():
        return {}
    with open(path, newline="") as f:
        return {r[key]: r for r in csv.DictReader(f)}


def write_csv(path: Path, cols: list, rows) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r.get("start") or r.get("first_seen") or "", r[cols[0]])))
    tmp.replace(path)


def merge(att: dict, pod: str, **fields) -> None:
    """Fill a row; a final outcome is never overwritten by a non-final one."""
    row = att.setdefault(pod, {c: "" for c in A_COLS} | {"pod": pod})
    for k, v in fields.items():
        if v in (None, ""):
            continue
        if k == "outcome" and row["outcome"] in FINAL and v not in FINAL:
            continue
        if k in ("start",) and row[k]:
            v = min(row[k], v)
        if k == "source" and row[k]:
            v = ",".join(sorted(set(row[k].split(",")) | {v}))
        row[k] = v


def from_s3(att: dict, prefix: str) -> None:
    for job in gdal.ReadDir(f"/vsis3/{prefix}/attempts/") or []:
        for name in gdal.ReadDir(f"/vsis3/{prefix}/attempts/{job}/") or []:
            if not name.endswith(".json"):
                continue
            m = read_json(f"{prefix}/attempts/{job}/{name}") or {}
            merge(att, m.get("pod") or name[:-5], job=m.get("job", job), index=str(m.get("index", "")),
                  dtm_id=m.get("dtm_id"), node=m.get("node"), outcome=m.get("outcome") or "started",
                  reason=(m.get("error") or "")[:200], start=iso(m.get("start")), end=iso(m.get("end")),
                  source="marker")
    # rows seen only through kubectl know job + index: the job's frozen todo list gives the DTM
    todo = {}
    for r in att.values():
        if not r["dtm_id"] and r["job"] and r["index"].isdigit():
            if r["job"] not in todo:
                with tempfile.TemporaryDirectory() as d:
                    f = Path(d) / "t.txt"
                    try:
                        s3.get(f"{prefix}/todo/{r['job']}.txt", f)
                        todo[r["job"]] = f.read_text().split()
                    except IOError:
                        todo[r["job"]] = []
            ids = todo[r["job"]]
            if int(r["index"]) < len(ids):
                r["dtm_id"] = ids[int(r["index"])]
    # finished DTMs, for runs before the markers: one row per DTM, unless a marker covers it
    covered = {r["dtm_id"] for r in att.values() if r["outcome"] in ("succeeded", "already_done")}
    for name in gdal.ReadDir(f"/vsis3/{prefix}/done/") or []:
        dtm = name[:-5]
        if not name.endswith(".json") or dtm in covered:
            continue
        side = read_json(f"{prefix}/done/{name}") or {}
        node = (side.get("upload") or {}).get("node")
        st = gdal.VSIStatL(f"/vsis3/{prefix}/done/{name}")
        end = st.mtime if st else None
        wall = (side.get("resources") or {}).get("wall_s")
        # the kubectl/CSV row for the same DTM on the same node is this attempt: mark it done
        same = [p for p, r in att.items() if r["dtm_id"] == dtm and r["node"] == node
                and r["outcome"] not in BAD]
        if same:
            att[same[0]]["outcome"] = "succeeded"
        merge(att, same[0] if same else f"done:{dtm}", dtm_id=dtm, node=node, outcome="succeeded",
              start=iso(end - wall) if end and wall else "", end=iso(end), source="done")


def from_kubectl(att: dict) -> set:
    """Pods and events still in the cluster; returns the names of pods still running."""
    running = set()
    for app in APPS:
        pods = kubectl("-n", NS, "get", "pods", "-l", f"app={app}")
        for p in (pods or {}).get("items", []):
            md, st = p["metadata"], p.get("status", {})
            term = {}
            for cs in st.get("containerStatuses") or []:
                if cs["name"] in ("dtm", "assemble"):
                    term = (cs.get("state") or {}).get("terminated") or {}
            phase = st.get("phase", "")
            outcome = {"Succeeded": "succeeded", "Failed": "failed"}.get(phase, phase.lower())
            if md.get("deletionTimestamp") and outcome not in FINAL:
                outcome = "evicted"
            if outcome in ("running", "pending"):
                running.add(md["name"])
            merge(att, md["name"], job=md.get("labels", {}).get("job-name"),
                  index=md.get("annotations", {}).get("batch.kubernetes.io/job-completion-index"),
                  node=p["spec"].get("nodeName"), outcome=outcome,
                  reason=term.get("reason") or st.get("reason"), start=iso(st.get("startTime")),
                  end=iso(term.get("finishedAt") or md.get("deletionTimestamp")), source="kubectl")
    for e in (kubectl("-n", NS, "get", "events") or {}).get("items", []):
        obj, name = e.get("involvedObject", {}), e.get("involvedObject", {}).get("name", "")
        if obj.get("kind") != "Pod" or not name.startswith("hirise-") or name.startswith("hirise-nrp"):
            continue
        m = re.match(r"(.+)-(\d+)-[a-z0-9]{5}$", name)
        when = iso(e.get("lastTimestamp") or e.get("eventTime"))
        if e.get("reason") == "Scheduled":
            n = re.search(r" to (\S+)$", e.get("message", ""))
            merge(att, name, job=m.group(1) if m else "", index=m.group(2) if m else "",
                  node=n.group(1) if n else "", start=when, source="kubectl")
        elif e.get("reason") in ("TaintManagerEviction", "Evicted", "Preempted"):
            merge(att, name, outcome="evicted", reason=e["reason"], end=when, source="kubectl")
    return running


def node_rows(att: dict, live: bool) -> dict:
    nodes = read_csv(NODES, "node")
    for n in sorted({r["node"] for r in att.values() if r["node"]}):
        row = nodes.get(n) or {c: "" for c in N_COLS}
        if live and not row.get("institution"):
            items = (kubectl("get", "nodes", "-l", f"kubernetes.io/hostname={n}") or {}).get("items", [])
            if items:
                labels = items[0]["metadata"]["labels"]
                row.update({k: labels.get(v, "") for k, v in LABELS.items()})
                row["ror_id"] = row["ror_id"].replace("ror.org_", "https://ror.org/")
        mine = [r for r in att.values() if r["node"] == n]
        times = sorted(t for r in mine for t in (r["start"], r["end"]) if t)
        row.update(node=n, first_seen=times[0] if times else "", last_seen=times[-1] if times else "",
                   attempts=len(mine), succeeded=sum(r["outcome"] in ("succeeded", "already_done") for r in mine),
                   failed=sum(r["outcome"] in BAD for r in mine))
        nodes[n] = row
    return nodes


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--no-live", action="store_true", help="skip kubectl (S3 and the CSV only)")
    a = p.parse_args()
    s3.configure(inside=os.environ.get("S3_INSIDE") == "1")
    prefix = f"{os.environ['S3_BUCKET']}/hirise"
    OUT.mkdir(parents=True, exist_ok=True)

    att = read_csv(ATTEMPTS, "pod")
    for r in att.values():  # older CSVs lack columns
        for c in A_COLS:
            r.setdefault(c, "")
        r["start"], r["end"] = iso(r["start"]), iso(r["end"])
    running = set() if a.no_live else from_kubectl(att)
    from_s3(att, prefix)
    for name, r in att.items():  # a started attempt that is not running any more was killed
        if r["outcome"] in ("started", "running", "pending", "gone", "") and name not in running \
                and not a.no_live:
            r["outcome"] = "killed"
    write_csv(ATTEMPTS, A_COLS, att.values())
    nodes = node_rows(att, live=not a.no_live)
    write_csv(NODES, N_COLS, nodes.values())
    bad = sum(r["outcome"] in BAD for r in att.values())
    print(f"{time.strftime('%H:%M:%S')}: {len(att)} pod attempts ({bad} failed/evicted/killed) "
          f"on {len(nodes)} nodes at {len({r['institution'] for r in nodes.values()} - {''})} "
          f"institutions -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
