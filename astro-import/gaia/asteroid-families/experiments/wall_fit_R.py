import numpy as np
from scipy.optimize import least_squares
from sphere_fit import *
P = load("1001_vesta.csv"); lab,o = comps(P); cl=P[lab==o[1]]; bd=P[lab==o[0]]
bc = bd.mean(0); cc = cl.mean(0)
print("clump centroid",cc.round(4),"body centroid",bc.round(4))
res=[]
for R in (0.05,0.08,0.12,0.2,0.3,0.5,1.0):
    best=None
    for s in range(30):
        rng=np.random.default_rng(s); d=rng.normal(size=3); d/=np.linalg.norm(d)
        c0=cc+R*d
        f=lambda c: np.linalg.norm(cl-c,axis=1)-R
        r=least_squares(f,c0)
        if best is None or r.cost<best.cost: best=r
    c=best.x; rms=np.sqrt(2*best.cost/len(cl))
    side = np.dot(c-cc, bc-cc)/np.linalg.norm(bc-cc)/R   # +1: centre towards body
    print(f"R={R}: centre=({c[0]:.4f},{c[1]:.4f},{c[2]:.4f}) rms={rms:.5f} cos(centre direction vs body)={side:+.2f}")
    res.append((R,*c,rms))
np.save("data/proper/wall_fit_R.npy",np.array(res))
