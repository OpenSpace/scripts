"""Investigate the thin separated clump at the low-a_p edge of the Vesta family (Nesvorny 2026 catalog, FIN 1001).
`select`: label the clump (second-largest connected component at 0.002 AU link distance in proper-element space) and
write an objects CSV (clump members + an equal random sample of the main body) in proper_elements.py's format."""
import csv, pathlib, sys
import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
import os; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import proper_elements as pe
FILE, TAG = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("1001_vesta.csv", "vesta")
EPS = float(sys.argv[3]) if len(sys.argv) > 3 else 0.002

HERE = pathlib.Path(__file__).parent.parent
V = np.loadtxt(HERE / "output" / "catalog" / FILE, skiprows=2, delimiter=",", usecols=(3, 4, 5, 8))
P = V[:, :3]
pairs = cKDTree(P).query_pairs(EPS, output_type="ndarray")
g = sp.coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(P),) * 2)
n, lab = connected_components(g, directed=False)
sizes = np.bincount(lab)
order = np.argsort(-sizes)
print("component sizes", sizes[order][:6])
rows = pe.read_sync("C:/OpenSpace/OpenSpaceData/sync/http")
ok = np.array([int(x) in rows and ",2025-11-21." in rows[int(x)] for x in V[:, 3]]) & (V[:, 3] > 0)
rng = np.random.default_rng(3)
groups = [("body", lab == order[0])] + [(f"clump{i}", lab == order[i]) for i in range(1, 4) if sizes[order[i]] >= 300]
sel = []
for name, m in groups:
    idx = np.flatnonzero(m & ok)
    if len(idx) > 700:
        idx = rng.choice(idx, size=700, replace=False)
    sel += [(name, k) for k in idx]
    mm = P[m]
    print(f"{name}: {m.sum()} members, {len(idx)} with usable orbits; a_p {mm[:,0].min():.3f}-{mm[:,0].max():.3f} e_p {mm[:,1].min():.3f}-{mm[:,1].max():.3f} sin_i {mm[:,2].min():.3f}-{mm[:,2].max():.3f}")
out = HERE / ("data/proper/" + TAG + "_objects.csv")
with open(out, "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["number", "epoch", "e", "a", "i", "om", "w", "ma", "a_p_pub", "e_p_pub", "sin_ip_pub", "family"])
    for grp, k in sel:
        f = next(csv.reader([rows[int(V[k, 3])]]))
        w.writerow([int(V[k, 3]), f[1][:10], *f[2:8], *P[k], grp])
