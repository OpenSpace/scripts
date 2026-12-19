"""Convert Gaia DR4 AsteroidFamilyProperElements.parquet into OpenSpace point-cloud CSVs.

One CSV per group (see families_common.py): Gaia's four families and the rest. With --exclude-catalog the rest also
leaves out objects that are members of any Nesvorny (2026) family (used by the combined asset).
This is proper-element space, not physical space: x = a_p, y = e_p * scale, z = sin(i_p) * scale, all in AU then
written in km (RenderablePointCloud has no AU unit). The a_p, e_p, sin_ip columns keep the raw values.
Also writes groups.json (count and median a_p, e_p, sin_ip per group, used for the labels in the asset).
"""
import argparse
import csv
import json
import pathlib

import numpy as np

import families_common as fc

AU_KM = 149597870.7


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default=fc.HERE / "AsteroidFamilyProperElements.parquet")
    p.add_argument("--exclude-catalog", action="store_true",
                   help="drop background objects that are in a Nesvorny (2026) family (needs data/nesvorny)")
    p.add_argument("--output", default=fc.HERE / "output")
    p.add_argument("--scale", type=float, default=1.0, help="multiplier for e_p and sin(i_p) axes (AU per unit)")
    a = p.parse_args()

    t, groups, keep = fc.load(a.input, fc.catalog_numbers() if a.exclude_catalog else None)
    print(f"dropping {(~keep).sum()} rows (e_p > 1, or background objects already in a catalog family with --exclude-catalog)")
    col = lambda n: np.array(t[n])
    ap, ep, si = col("ap").astype(float), col("ep").astype(float), col("sin_ip").astype(float)
    x, y, z = ap * AU_KM, ep * a.scale * AU_KM, si * a.scale * AU_KM
    out = pathlib.Path(a.output)
    out.mkdir(parents=True, exist_ok=True)

    cols = ["x", "y", "z", "a_p", "e_p", "sin_ip", "number_mp", "source_id", "lyapunov_exp", "integration_time"]
    data = [x, y, z, ap, ep, si, col("number_mp"), col("source_id"), col("lyapunov_exp"), col("integration_time")]
    stats = {}
    for name in sorted(set(groups.tolist())):
        m = (groups == name) & keep
        with open(out / f"{name}.csv", "w", newline="") as fh:
            fh.write(f"# Gaia DR4 asteroid proper elements, {name}; x=a_p, y=e_p*{a.scale}, z=sin(i_p)*{a.scale}, "
                     f"in km (1 AU = {AU_KM} km)\n")
            w = csv.writer(fh)
            w.writerow(cols)
            w.writerows(zip(*[d[m].tolist() for d in data]))
        stats[name] = {"count": int(m.sum()),
                       "center": [round(float(np.median(v[m])), 3) for v in (ap, ep, si)]}
        print(f"{name}.csv: {m.sum()} rows")
    (out / "groups.json").write_text(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
