"""Profile one per-DTM job the way an NRP pod would run it, to size its resource request.

  python3 qa/profile_job.py --cpus 4 [--fresh] DTM_ID

Runs per_dtm/process_dtm.py pinned to --cpus cores with HIRISE_THREADS=--cpus, samples the
process tree every 2 s (CPU cores in use, RSS), and reports per-phase and whole-run averages
and peaks. NRP's rules: limits within 20 % of requests, CPU use 20-200 % and memory use
20-150 % of the request. --fresh uses an empty work dir so the download is included.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
TICK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def tree(pid: int) -> list:
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        out.append(p)
        try:
            for t in os.listdir(f"/proc/{p}/task"):
                kids = Path(f"/proc/{p}/task/{t}/children").read_text().split()
                todo += [int(k) for k in kids]
        except OSError:
            pass
    return out


def sample(pid: int) -> tuple:
    cpu = rss = 0
    for p in tree(pid):
        try:
            f = Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()
            cpu += int(f[11]) + int(f[12])  # utime + stime (fields 14, 15)
            rss += int(Path(f"/proc/{p}/statm").read_text().split()[1]) * PAGE
        except OSError:
            pass
    return cpu / TICK, rss


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dtm_id")
    p.add_argument("--cpus", type=int, default=4)
    p.add_argument("--fresh", action="store_true", help="empty work dir: include the download")
    a = p.parse_args()

    work = Path(tempfile.mkdtemp(prefix="hirise-prof-", dir=Path.home())) if a.fresh else None
    env = dict(os.environ, HIRISE_THREADS=str(a.cpus))
    cmd = ["taskset", "-c", f"0-{a.cpus - 1}", sys.executable, "-u",
           str(HERE / "per_dtm" / "process_dtm.py"), "--dtm-id", a.dtm_id, "--force"]
    if work:
        cmd += ["--work", str(work)]
    t0 = time.time()
    logf = Path(tempfile.mkstemp(prefix="hirise-prof-", suffix=".log")[1])
    proc = subprocess.Popen(cmd, env=env, stdout=open(logf, "w"), stderr=subprocess.STDOUT)
    rows, last_cpu, last_t, phase = [], 0.0, t0, "start"
    while True:
        lines = [x for x in logf.read_text(errors="replace").splitlines() if x.strip()]
        phase = lines[-1].strip()[:60] if lines else phase
        done = proc.poll() is not None
        cpu, rss = sample(proc.pid)
        now = time.time()
        if not done:
            rows.append({"t": round(now - t0, 1), "cores": (cpu - last_cpu) / (now - last_t),
                         "rss_gb": rss / 1e9, "phase": phase})
            last_cpu, last_t = cpu, now
        if done:
            break
        time.sleep(2)
    log = logf.read_text(errors="replace").splitlines()
    logf.unlink()
    wall = time.time() - t0

    cores = [r["cores"] for r in rows[1:]] or [0]
    rss = [r["rss_gb"] for r in rows] or [0]
    avg = sum(cores) / len(cores)
    print("\n".join(log[-15:]))
    print(f"\nexit {proc.returncode}, wall {wall:.0f} s, {len(rows)} samples, cpus {a.cpus}")
    print(f"CPU cores used: mean {avg:.2f} ({100 * avg / a.cpus:.0f}% of {a.cpus}), "
          f"max {max(cores):.2f}")
    print(f"RSS: mean {sum(rss) / len(rss):.2f} GB, peak {max(rss):.2f} GB")
    # coarse timeline: 20 buckets
    n = max(1, len(rows) // 20)
    for i in range(0, len(rows), n):
        g = rows[i:i + n]
        print(f"  t={g[0]['t']:6.0f}s  cores {sum(r['cores'] for r in g) / len(g):5.2f}  "
              f"rss {max(r['rss_gb'] for r in g):5.2f} GB  {g[-1]['phase']}")
    out = HERE / "qa" / f"profile_{a.dtm_id}_{a.cpus}cpu.json"
    if work:
        subprocess.run(["rm", "-rf", str(work)])
    try:
        Path(os.environ.get("HIRISE_WORK", Path.home() / "mars-imports-work/hirise"), "qa",
             out.name).write_text(json.dumps({"wall_s": wall, "cpus": a.cpus, "rows": rows}))
    except OSError:
        pass
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
