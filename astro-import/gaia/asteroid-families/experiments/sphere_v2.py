import numpy as np, sys
from sphere_fit import *
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
def vm(P, a0):  # m/s, Gauss metric
    vo=29780/np.sqrt(a0); return np.c_[P[:,0]/a0*np.sqrt(1.25),P[:,1]*np.sqrt(2),P[:,2]*np.sqrt(2)]*vo
cases=[("1001_vesta.csv","Vesta"),("1002_flora.csv","Flora")]
import glob
for f in glob.glob(str(HERE/"output/catalog/*erigone*")): cases.append((pathlib.Path(f).name,"Erigone"))
fig,axs=plt.subplots(len(cases),3,figsize=(17,5*len(cases)))
for r,(f,nm) in enumerate(cases):
    P=load(f); lab,o=comps(P); sz=np.bincount(lab)[o]; print(nm,len(P),"comps",sz[:4])
    a0=np.median(P[:,0]); cen=np.median(P,0); S=vm(P,a0)
    ax=axs[r]
    cols=np.array(["g","r","b","m"]); ci=np.zeros(len(P),int)
    for k in (1,2,3): ci[lab==o[k]]=k
    for k in range(4):
        m=ci==k
        if m.sum(): 
            ax[0].scatter(P[m,0],P[m,2],s=1,c=cols[k]); ax[1].scatter(P[m,0],P[m,1],s=1,c=cols[k]); ax[2].scatter(P[m,1],P[m,2],s=1,c=cols[k])
    ax[0].set_title(nm+" a_p vs sin i"); ax[1].set_title("a_p vs e"); ax[2].set_title("e vs sin i")
    # sphere fit to each non-main component and to the main body's wall nearest to it
    for k in (1,2):
        if sz[k]<100: continue
        M=S[lab==o[k]]; c,R,res=sphere(M); pc,pn,pres=plane(M)
        print(f"  comp{k} n={len(M)} sphere R={R:.0f} m/s rms={res.std():.1f} | plane rms={pres.std():.1f} | extent(rms from centroid)={np.linalg.norm(M-M.mean(0),axis=1).std():.0f}")
        tb=cKDTree(S[lab==o[0]]); d,_=tb.query(M); w=M[d<np.percentile(d,10)]
        if len(w)>20: c,R,res=sphere(w); print(f"   wall(10% nearest body) n={len(w)} sphere R={R:.0f} rms={res.std():.1f} centre offset from family median {np.linalg.norm(c-S.mean(0)):.0f} m/s")
plt.tight_layout(); plt.savefig("data/proper/cuts_three.png",dpi=70)
