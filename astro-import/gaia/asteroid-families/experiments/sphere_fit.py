"""Fit spheres/planes to the wall between the Vesta clump and body (and Flora pieces) in (a_p, e_p, sin i_p)."""
import sys, numpy as np, scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from scipy.optimize import least_squares
import pathlib
HERE = pathlib.Path(__file__).parent.parent
def load(f):
    return np.loadtxt(HERE/"output"/"catalog"/f, skiprows=2, delimiter=",", usecols=(3,4,5))
def comps(P, eps=0.002):
    pr = cKDTree(P).query_pairs(eps, output_type="ndarray")
    g = sp.coo_matrix((np.ones(len(pr)), (pr[:,0], pr[:,1])), shape=(len(P),)*2)
    n, lab = connected_components(g, directed=False)
    o = np.argsort(-np.bincount(lab)); return lab, o
def sphere(P):
    A = np.c_[2*P, np.ones(len(P))]; b = (P**2).sum(1)
    s = np.linalg.lstsq(A, b, rcond=None)[0]
    c = s[:3]; r = np.sqrt(s[3] + c@c)
    # geometric refine
    f = lambda q: np.linalg.norm(P-q[:3], axis=1)-q[3]
    q = least_squares(f, np.r_[c, r]).x
    return q[:3], q[3], f(q)
def plane(P):
    c = P.mean(0); u,s,vt = np.linalg.svd(P-c); n = vt[2]; return c, n, (P-c)@n
def report(name, S):
    c, r, res = sphere(S); pc, pn, pres = plane(S)
    print(f"{name}: n={len(S)} sphere centre a={c[0]:.4f} e={c[1]:.4f} sini={c[2]:.4f} R={r:.4f} rms={res.std():.5f} | plane rms={pres.std():.5f} normal={np.round(pn,3)}")
    return c, r
if __name__ == "__main__":
    out = {}
    P = load("1001_vesta.csv"); lab, o = comps(P)
    clump = lab == o[1]; body = lab == o[0]
    print("vesta comps", np.bincount(lab)[o][:4])
    tb = cKDTree(P[body]); tc = cKDTree(P[clump])
    d_c, _ = tb.query(P[clump]); d_b, _ = tc.query(P[body])
    for thr in (0.004, 0.006):
        sc = P[clump][d_c < thr]; sb = P[body][d_b < thr]
        print(f"thr {thr}: clump-side {len(sc)} body-side {len(sb)}")
        if len(sc) > 20: report(" clump wall", sc)
        if len(sb) > 20: report(" body wall ", sb)
        if len(sc)+len(sb) > 40: report(" both      ", np.r_[sc, sb])
    report("whole clump", P[clump]); report("whole body ", P[body])
    # clump outer shell: for each clump point, is it on convex hull?
    from scipy.spatial import ConvexHull
    for nm, M in (("clump", P[clump]), ("body", P[body])):
        h = ConvexHull(M); S = M[np.unique(h.simplices)]
        report(nm+" hull verts", S)
