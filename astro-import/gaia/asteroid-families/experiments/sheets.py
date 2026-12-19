"""Find thin dense sheets (the bright streaks/walls) in a family: high local density -> connected components -> plane and sphere fits."""
import numpy as np, sys, pathlib
from scipy.spatial import cKDTree
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from sphere_fit import load, sphere, plane
HERE = pathlib.Path(__file__).parent.parent
def sheets(P, k=10, pct=96, minpts=60, link=None):
    t = cKDTree(P); d, _ = t.query(P, k=k+1); r = d[:, -1]
    sel = np.flatnonzero(r <= np.percentile(r, 100-pct))
    S = P[sel]; link = link or 2.5*np.median(r[sel])
    ts = cKDTree(S); pr = ts.query_pairs(link, output_type="ndarray")
    g = sp.coo_matrix((np.ones(len(pr)), (pr[:, 0], pr[:, 1])), shape=(len(S),)*2)
    n, lab = connected_components(g, directed=False)
    out = []
    for c in np.argsort(-np.bincount(lab)):
        m = lab == c
        if m.sum() < minpts: break
        Q = S[m]; ctr = Q.mean(0); u, s, vt = np.linalg.svd(Q-ctr, full_matrices=False)
        thick, ext = s[2]/np.sqrt(len(Q)), s[0]/np.sqrt(len(Q))
        if thick/ext > 0.12: continue   # not sheet-like (a thin sheet has smallest/largest spread ratio small)
        pn = vt[2]; res_pl = ((Q-ctr)@pn).std()
        cs, R, res = sphere(Q)
        out.append(dict(n=int(m.sum()), centre=ctr, normal=pn, extent=ext, thick=thick, plane_rms=res_pl, sph_R=R, sph_c=cs, sph_rms=res.std(), pts=Q))
    return out
if __name__ == "__main__":
    for f in sys.argv[1:]:
        P = load(f)
        for s in sheets(P):
            print(f"{f}: sheet n={s['n']} centroid={np.round(s['centre'],3)} normal={np.round(s['normal'],2)} thickness={s['thick']:.4f} extent={s['extent']:.3f} plane_rms={s['plane_rms']:.4f} sphere R={s['sph_R']:.3f} rms={s['sph_rms']:.4f}")
