import numpy as np
from sphere_fit import *
P = load("1001_vesta.csv"); lab,o = comps(P); cl=P[lab==o[1]]; bd=P[lab==o[0]]
def edge(M, which, w=0.003, nmin=3):
    k = np.floor(M[:,1:]/w).astype(int); out=[]
    keys = {}
    for i,kk in enumerate(map(tuple,k)): keys.setdefault(kk,[]).append(i)
    for kk,ix in keys.items():
        if len(ix)>=nmin:
            s = M[ix]; j = np.argmax(s[:,0]) if which=="max" else np.argmin(s[:,0])
            out.append(s[j])
    return np.array(out)
ec = edge(cl,"max")                      # clump face towards the body
# body edge only where the clump is: restrict body cells to the clump's (e,sini) range
m = (bd[:,1]>cl[:,1].min())&(bd[:,1]<cl[:,1].max())&(bd[:,2]>cl[:,2].min())&(bd[:,2]<cl[:,2].max())&(bd[:,0]<2.32)
eb = edge(bd[m],"min")
print("edge pts", len(ec), len(eb), "a range clump-face", ec[:,0].min(), ec[:,0].max(), "body-edge", eb[:,0].min(), eb[:,0].max())
for nm,S in (("clump face",ec),("body edge",eb),("both",np.r_[ec,eb])):
    c,R,res = sphere(S); pc,pn,pres = plane(S)
    print(f"{nm}: n={len(S)} sphere centre=({c[0]:.4f},{c[1]:.4f},{c[2]:.4f}) R={R:.4f} rms={res.std():.5f} | plane rms={pres.std():.5f} normal={np.round(pn,3)}")
np.save("data/proper/vesta_wall_edge.npy", np.r_[ec,eb])
