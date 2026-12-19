"""Build SBDB-format orbit CSVs (RenderableOrbitalKepler, Format = "SBDB") for the asteroids Rubin (X05) has observed.

Needs data/rubin/rubin_objects.csv (fetch_rubin_objects.py). Two files in output/rubin/:
  rubin_numbered.csv    numbered asteroids: rows copied from the SBDB files OpenSpace already synced (same as family_orbits.py)
  rubin_unnumbered.csv  unnumbered objects: JPL SBDB Query API rows for objects first observed on or after --since
                        (2025-06-01, Rubin's first submissions), matched to Rubin's provisional designations.
                        Unnumbered objects first observed earlier are not covered.
Writes counts.json (used by the asset). Query API: https://ssd-api.jpl.nasa.gov/doc/sbdb_query.html
"""
import argparse
import csv
import json
import pathlib
import re
import urllib.parse
import urllib.request

import family_orbits as fo

HERE = pathlib.Path(__file__).parent
FIELDS = "full_name,pdes,epoch_cal,e,a,i,om,w,ma,per"


def jpl_rows(since):
    q = urllib.parse.urlencode({"fields": FIELDS, "sb-kind": "a", "full-prec": "1",
                                "sb-cdata": json.dumps({"AND": [f"first_obs|GE|{since}"]})})
    with urllib.request.urlopen("https://ssd-api.jpl.nasa.gov/sbdb_query.api?" + q, timeout=300) as r:
        return json.load(r)["data"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rubin", default=HERE / "data" / "rubin" / "rubin_objects.csv")
    p.add_argument("--sync", default="C:/OpenSpace/OpenSpaceData/sync/http")
    p.add_argument("--since", default="2025-06-01")
    p.add_argument("--output", default=HERE / "output" / "rubin")
    a = p.parse_args()
    out = pathlib.Path(a.output)
    out.mkdir(parents=True, exist_ok=True)

    objs = list(csv.DictReader(open(a.rubin)))
    numbers = {int(r["permid"]) for r in objs if r["permid"].isdigit()}
    provids = {r["provid"] for r in objs if not r["permid"] and r["provid"]}

    rows = {}
    for f in fo.latest_files(a.sync):
        for line in open(f, encoding="utf-8").read().splitlines()[1:]:
            m = re.match(r'"\s*(\d+)\s', line)
            if m:
                rows.setdefault(int(m.group(1)), line)
    numbered = [rows[n] for n in sorted(numbers) if n in rows]
    (out / "rubin_numbered.csv").write_text(fo.HEADER + "\n" + "\n".join(numbered) + "\n", encoding="utf-8")
    print(f"rubin_numbered.csv: {len(numbered)} of {len(numbers)} numbered objects")

    seen, unnumbered = set(), []
    for name, pdes, epoch, e, aa, i, om, w, ma, per in jpl_rows(a.since):
        if pdes in provids and pdes not in seen and None not in (e, aa, i, om, w, ma, per):
            seen.add(pdes)
            name = name.strip().replace(",", " ")
            unnumbered.append(f'"{name}",{epoch},{e},{aa},{i},{om},{w},{ma},{per}')
    (out / "rubin_unnumbered.csv").write_text(fo.HEADER + "\n" + "\n".join(unnumbered) + "\n", encoding="utf-8")
    print(f"rubin_unnumbered.csv: {len(unnumbered)} of {len(provids)} unnumbered objects")
    (out / "counts.json").write_text(json.dumps({"numbered": len(numbered), "unnumbered": len(unnumbered),
                                                 "numbered_total": len(numbers), "unnumbered_total": len(provids)}))


if __name__ == "__main__":
    main()
