"""Pick DTMs for the stereo-choice check (phase 2).

Candidates: in ESRI's set, no other DTM overlapping (so ESRI's pixels must come
from this DTM), equirectangular, both reduced orthos available, not crossing 180°.

The sample is balanced so the candidate rules disagree: for each combination of
"lower emission is the left image" and "left image is the earlier one", take
N DTMs, spread over latitude band, DTM resolution and release year.

  python select_sample.py --per-combo 4      -> data/stereo/sample.csv
"""

import argparse
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-combo", type=int, default=4)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    inv = pd.read_csv(DATA / "inventory.csv", parse_dates=["dtm_date"])
    c = inv[
        inv["in_esri"]
        & inv["overlap_ids"].isna()
        & (inv["projection"] == "EQUIRECTANGULAR")
        & inv["left_reduced_url"].notna()
        & inv["right_reduced_url"].notna()
        & ~((inv["min_lon"] < 180) & (inv["max_lon"] > 180))
    ].copy()
    c["low_em_is_left"] = c["left_emission"] <= c["right_emission"]
    c["left_is_earlier"] = c["left_time"] <= c["right_time"]
    c["lat_band"] = pd.cut(((c["min_lat"] + c["max_lat"]) / 2).abs(), [0, 20, 40, 90], labels=["0-20", "20-40", "40+"])
    c["year"] = c["dtm_date"].dt.year
    print(f"{len(c)} candidates")
    print(pd.crosstab(c["low_em_is_left"], c["left_is_earlier"]))

    picks = []
    for _, g in c.groupby(["low_em_is_left", "left_is_earlier"]):
        g = g.sample(frac=1, random_state=args.seed)
        chosen, seen = [], set()
        # Greedy: prefer an unseen (lat band, scale) pair each time, then anything.
        for _, r in g.iterrows():
            key = (r["lat_band"], round(r["map_scale_m"]))
            if key not in seen:
                chosen.append(r)
                seen.add(key)
            if len(chosen) == args.per_combo:
                break
        for _, r in g.iterrows():
            if len(chosen) == args.per_combo:
                break
            if not any(r["dtm_id"] == x["dtm_id"] for x in chosen):
                chosen.append(r)
        picks += chosen

    s = pd.DataFrame(picks)
    cols = ["dtm_id", "map_scale_m", "lat_band", "year", "min_lat", "max_lat", "min_lon", "max_lon",
            "left_obs", "right_obs", "left_emission", "right_emission", "left_incidence", "right_incidence",
            "left_time", "right_time", "low_em_is_left", "left_is_earlier", "left_reduced_url", "right_reduced_url",
            "c1_lat", "c1_lon", "c2_lat", "c2_lon", "c3_lat", "c3_lon", "c4_lat", "c4_lon"]
    out = DATA / "stereo" / "sample.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    s[cols].to_csv(out, index=False)
    print(s[["dtm_id", "map_scale_m", "lat_band", "year", "left_emission", "right_emission",
             "low_em_is_left", "left_is_earlier"]].to_string(index=False))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
