"""Pick the pilot DTMs: a small, deterministic sample that exercises what the full run will.

  /usr/bin/python3 nrp/pilot.py                                  # show the pick
  AWS_PROFILE=nrp S3_BUCKET=... /usr/bin/python3 nrp/pilot.py --upload hirise-pilot
  S3_BUCKET=... nrp/submit.sh hirise-pilot todo 10               # runs exactly that list

The pick (about 30 of the v1 list):
  - overlap clusters (connected by inventory overlap_ids), at least one mixing 1 m and 2 m,
    so the assembly pass has contested pages to resolve;
  - 1 m and 2 m DTMs across the ortho-size range, including the largest, for memory, scratch
    and run time;
  - the odd map scales (0.8 m, 1.5 m) and a spread of latitudes.
DTMs already done in S3 or listed in --skip are left out. --upload writes the list to
s3://$S3_BUCKET/hirise/todo/NAME.txt, which nrp/submit.sh NAME todo then uses as is.
"""

import argparse
import csv
import os
import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
INVENTORY = HERE.parent / "data" / "inventory.csv"
SEED = 2026


def v1_rows() -> list:
    with open(INVENTORY, newline="") as f:  # same filter as per_dtm.process_dtm.v1_rows
        return [r for r in csv.DictReader(f)
                if r["projection"] == "EQUIRECTANGULAR" and r["chosen_ortho_url"]]


def clusters(rows: list) -> list:
    """Connected groups of overlapping v1 DTMs, largest first."""
    ids = {r["dtm_id"] for r in rows}
    nbr = {r["dtm_id"]: {o for o in r["overlap_ids"].split() if o in ids} for r in rows}
    for a, bs in list(nbr.items()):
        for b in bs:
            nbr[b].add(a)
    seen, out = set(), []
    for a in sorted(nbr):
        if a in seen or not nbr[a]:
            continue
        group, stack = set(), [a]
        while stack:
            x = stack.pop()
            if x not in group:
                group.add(x)
                stack.extend(nbr[x] - group)
        seen |= group
        out.append(sorted(group))
    return sorted(out, key=lambda g: (-len(g), g[0]))


def size(r) -> float:
    return float(r["chosen_ortho_bytes"] or 0)


def pick(rows: list, skip: set, n_size: int = 8) -> list:
    rng = random.Random(SEED)
    by_id = {r["dtm_id"]: r for r in rows}
    rows = [r for r in rows if r["dtm_id"] not in skip]
    chosen = {}

    def take(r, why):
        chosen.setdefault(r["dtm_id"], why)

    # overlap clusters of 2-4 DTMs: one mixed 1 m / 2 m, then two more
    small = [g for g in clusters(list(by_id.values())) if 2 <= len(g) <= 4 and not set(g) & skip]
    mixed = [g for g in small if len({by_id[d]["dtm_type"] for d in g}) == 2]
    groups = mixed[:1] + [g for g in rng.sample(small, min(len(small), 6)) if g not in mixed[:1]][:2]
    for g in groups:
        for d in g:
            take(by_id[d], f"overlap cluster of {len(g)}")

    # each type across the ortho-size range: one per size bin, plus the largest
    for typ, n in (("DTEEC", n_size), ("DTEED", n_size // 2 + 1)):
        rs = sorted((r for r in rows if r["dtm_type"] == typ), key=size)
        bins = [rs[i * len(rs) // n:(i + 1) * len(rs) // n] for i in range(n)]
        for b in bins:
            if b:
                take(rng.choice(b), f"{typ} size bin")
        take(rs[-1], f"largest {typ}")

    # odd scales, high latitudes
    odd = [r for r in rows if abs(float(r["map_scale_m"]) - 1) > 0.15 and abs(float(r["map_scale_m"]) - 2) > 0.1]
    for r in rng.sample(odd, min(2, len(odd))):
        take(r, f"odd scale {r['map_scale_m']} m")
    hi = [r for r in rows if abs(float(r["proj_center_lat"] or 0)) >= 50]
    for r in rng.sample(hi, min(2, len(hi))):
        take(r, "high latitude")
    return [(by_id[d], why) for d, why in chosen.items()]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upload", metavar="NAME", help="write the list to s3 .../hirise/todo/NAME.txt")
    ap.add_argument("--skip", nargs="*", default=[], help="DTM ids to leave out")
    a = ap.parse_args()

    skip = set(a.skip)
    if os.environ.get("S3_BUCKET"):
        sys.path.insert(0, str(HERE))
        import s3
        from osgeo import gdal
        s3.configure(inside=False)
        done = gdal.ReadDir(f"/vsis3/{os.environ['S3_BUCKET']}/hirise/done/") or []
        skip |= {n[:-5] for n in done if n.endswith(".json")}

    chosen = pick(v1_rows(), skip)
    print(f"{'dtm_id':36} {'scale':>5} {'lat':>6} {'ortho MB':>8}  why")
    for r, why in sorted(chosen, key=lambda x: x[1]):
        print(f"{r['dtm_id']:36} {r['map_scale_m']:>5} {float(r['proj_center_lat'] or 0):6.1f} "
              f"{size(r) / 1e6:8.0f}  {why}")
    tot = sum(size(r) for r, _ in chosen)
    print(f"{len(chosen)} DTMs, {tot / 1e9:.1f} GB of orthos to download"
          f" ({sum(r['dtm_type'] == 'DTEEC' for r, _ in chosen)} at 1 m,"
          f" {sum(r['dtm_type'] == 'DTEED' for r, _ in chosen)} at 2 m)")
    if a.upload:
        key = f"{os.environ['S3_BUCKET']}/hirise/todo/{a.upload}.txt"
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "list.txt"
            f.write_text("".join(r["dtm_id"] + "\n" for r, _ in chosen))
            s3.put(f, key)
        print(f"uploaded s3://{key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
