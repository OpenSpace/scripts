"""Shared grouping logic for asteroid_families.py (proper-element point clouds) and family_orbits.py (Kepler orbits).

Each Gaia DR4 object is put in one group: one of Gaia's own four families (family_membership), else "background".
Rows with proper e_p > 1 are dropped (kept in the Gaia table for completeness, but not physically meaningful, per
the Gaia DR4 asteroid families paper, appendix B).
For the combined asset, `exclude` (asteroid numbers in any Nesvorny family, see catalog_numbers) also drops background
objects that the catalog already draws as members of one of its families.
"""
import pathlib

import numpy as np
import pyarrow.parquet as pq

HERE = pathlib.Path(__file__).parent
NAMES = {221: "eos", 158: "koronis", 20: "massalia", 460: "scania"}
# group -> (asset id, display name, color); shared by the Gaia-only and combined assets
GAIA_INFO = {"eos": ("Eos", "Eos family (221)", (0.95, 0.55, 0.15)),
             "koronis": ("Koronis", "Koronis family (158)", (0.25, 0.65, 1.00)),
             "massalia": ("Massalia", "Massalia family (20)", (0.35, 0.90, 0.40)),
             "scania": ("Scania", "Scania family (460)", (0.95, 0.25, 0.75)),
             "background": ("Background", "Non-family asteroids", (0.45, 0.45, 0.50))}
DEFAULT_NESVORNY = HERE / "data" / "nesvorny"


def catalog_numbers(root=DEFAULT_NESVORNY):
    """Asteroid numbers that appear in any Nesvorny (2026) membership file."""
    ids = set()
    for path in (pathlib.Path(root) / "Membership").glob("*.fam3"):
        for line in path.read_text(errors="replace").splitlines():
            p = line.split()
            if len(p) >= 9 and p[-1].isdigit():
                ids.add(int(p[-1]))
    return ids


def load(parquet, exclude=None):
    """Returns (table as dict of lists, group name per row as an array, mask of rows to keep)."""
    t = pq.read_table(parquet).to_pydict()
    num = np.array(t["number_mp"])
    fam = np.array([-1 if v is None else int(v) for v in t["family_membership"]])
    groups = np.array(["background"] * len(num), dtype=object)
    for f, name in NAMES.items():
        groups[fam == f] = name
    keep = np.array(t["ep"]) <= 1.0
    if exclude is not None:
        keep &= ~((groups == "background") & np.isin(num, list(exclude)))
    return t, groups, keep
