"""Write per-group SBDB-format CSVs for RenderableOrbitalKepler (Format = "SBDB").

The Gaia table only has proper elements, so the osculating elements (e, a, i, om, w, ma, epoch) are taken from the
SBDB files OpenSpace already synced (sync/http/sssb_data_*), matched on asteroid number. Rows are copied verbatim, so
the epoch is whatever the newest synced version holds. Groups and file names are the same as asteroid_families.py
(see families_common.py).
"""
import argparse
import glob
import os
import pathlib
import re

import families_common as fc

HEADER = '"full_name","epoch_cal","e","a","i","om","w","ma","per"'


def latest_files(sync):
    for d in sorted(glob.glob(os.path.join(sync, "sssb_data_*"))):
        if not os.path.isdir(d):
            continue
        vers = [v for v in os.listdir(d) if v.isdigit() and os.path.isdir(os.path.join(d, v))]
        if vers:
            yield from glob.glob(os.path.join(d, max(vers, key=int), "*.csv"))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default=fc.HERE / "AsteroidFamilyProperElements.parquet")
    p.add_argument("--sync", default="C:/OpenSpace/OpenSpaceData/sync/http")
    p.add_argument("--output", default=fc.HERE / "output" / "orbits")
    a = p.parse_args()

    rows = {}
    for f in latest_files(a.sync):
        for line in open(f, encoding="utf-8").read().splitlines()[1:]:
            m = re.match(r'"\s*(\d+)\s', line)
            if m:
                rows.setdefault(int(m.group(1)), line)

    t, groups, keep = fc.load(a.input)
    out = pathlib.Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    for name in sorted(set(groups.tolist())):
        nums = [n for n, g, k in zip(t["number_mp"], groups, keep) if g == name and k]
        found = [rows[n] for n in sorted(nums) if n in rows]
        (out / f"{name}.csv").write_text(HEADER + "\n" + "\n".join(found) + "\n", encoding="utf-8")
        print(f"{name}.csv: {len(found)}/{len(nums)} rows")


if __name__ == "__main__":
    main()
