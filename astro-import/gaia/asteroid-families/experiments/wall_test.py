import numpy as np, glob, pathlib
from sphere_fit import *
from joint_sphere import wall
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
V,_ = wall("1001_vesta.csv"); F,_ = wall("1002_flora.csv"); W = np.r_[V,F]
c0, n, _ = plane(W)
files = sorted(glob.glob(str(HERE/"output/catalog/*.csv")))
allP=[]; fam=[]
for f in files:
    P=load(f); allP.append(P); fam += [pathlib.Path(f).stem]*len(P)
A=np.vstack(allP); fam=np.array(fam); print("members",len(A))
d=(A-c0)@n
print("plane normal",n.round(3),"offset centre",c0.round(4))
# restrict to the region where the plane is relevant: 2.1<a<2.6
bins=np.arange(-0.06,0.0601,0.001); h,_=np.histogram(d,bins); ctr=(bins[:-1]+bins[1:])/2
print("counts in 0.001-AU bins around d=0:"); 
for k in range(len(ctr)):
    if abs(ctr[k])<0.012: print(f"{ctr[k]:+.4f} {h[k]}")
# per-family: fraction within +-0.0015 of the plane vs +-0.0015 at offsets (control)
def frac(dd,off,w=0.0015): return ((dd>off-w)&(dd<off+w)).sum()
offs=np.r_[np.arange(-0.03,-0.004,0.002),np.arange(0.006,0.031,0.002)]
base=np.array([frac(d,o) for o in offs]); here=frac(d,0)
print("catalog: within +-0.0015 of plane:",here," control offsets mean %.0f sd %.0f"%(base.mean(),base.std()))
rows=[]
for fn in np.unique(fam):
    m=fam==fn; dd=d[m]
    if ((abs(dd)<0.03).sum()<300): continue
    ctrl=np.array([frac(dd,o) for o in offs]); h0=frac(dd,0)
    rows.append((fn,m.sum(),h0,ctrl.mean(),ctrl.std()))
rows.sort(key=lambda r:(r[2]-r[3])/max(r[4],1))
print("families crossing the plane (observed in-band vs control mean +/- sd; negative z = deficit):")
for fn,n_,h0,mu,sd in rows[:25]: print(f"{fn:28s} n={n_:6d} obs={h0:5d} ctrl={mu:7.1f}+-{sd:5.1f} z={(h0-mu)/max(sd,1):+.1f}")
fig,ax=plt.subplots(1,2,figsize=(14,5))
ax[0].bar(ctr,h,width=0.001); ax[0].set_xlabel("signed distance from Vesta/Flora wall plane (AU)"); ax[0].set_ylabel("catalog members")
sel=(A[:,0]>2.1)&(A[:,0]<2.6); h2,_=np.histogram(d[sel],bins); ax[1].bar(ctr,h2,width=0.001); ax[1].set_title("a_p 2.1-2.6 only")
plt.tight_layout(); plt.savefig("data/proper/wall_plane_hist.png",dpi=80)
