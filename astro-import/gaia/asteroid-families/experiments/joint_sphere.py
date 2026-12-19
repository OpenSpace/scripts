import numpy as np
from scipy.optimize import least_squares
from sphere_fit import *
def wall(file, k=1, thr=0.004):
    P = load(file); lab,o = comps(P); a=P[lab==o[0]]; b=P[lab==o[k]]
    ta, tb = cKDTree(a), cKDTree(b)
    da,_ = tb.query(a); db,_ = ta.query(b)
    return np.r_[a[da<thr], b[db<thr]], P
V,_ = wall("1001_vesta.csv"); F,_ = wall("1002_flora.csv")
print("wall pts Vesta",len(V),"Flora",len(F))
fit = np.load("data/proper/wall_fit_R.npy")
print("Flora-wall distance to Vesta-fitted spheres (AU): rms / median |d|")
for R,cx,cy,cz,rms in fit:
    d = np.linalg.norm(F-[cx,cy,cz],axis=1)-R
    print(f"  R={R}: rms={d.std():.4f} mean offset={d.mean():+.4f} median|d|={np.median(abs(d)):.4f}")
for nm,S in (("Vesta",V),("Flora",F),("joint",np.r_[V,F])):
    c,R,res = sphere(S); print(f"{nm}: sphere R={R:.3f} centre=({c[0]:.3f},{c[1]:.3f},{c[2]:.3f}) rms={res.std():.4f}")
# chance baseline: random re-positioning of Flora wall cloud via random rotation/offset is not meaningful; instead compare plane fit
for nm,S in (("joint",np.r_[V,F]),):
    c,n,r = plane(S); print("joint plane rms %.4f"%r.std(), "normal",n.round(3))
