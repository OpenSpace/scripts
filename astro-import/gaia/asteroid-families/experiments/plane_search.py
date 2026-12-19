"""For each family find the thin planar feature (streak/edge): scan plane normals, 1D histogram of signed distance, score = strongest sharp peak."""
import numpy as np, sys
from sphere_fit import load
N=4000; i=np.arange(N)+.5; ph=np.arccos(1-i/N); th=np.pi*(1+5**.5)*i   # hemisphere via full sphere, keep n_a>0
dirs=np.c_[np.cos(th)*np.sin(ph),np.sin(th)*np.sin(ph),np.cos(ph)]; dirs=dirs[dirs[:,0]>0.05]
def score(P, bw=0.0008, nb_side=8):
    best=(0,None,None)
    Pc=P-P.mean(0)
    for n in dirs:
        d=Pc@n; lo,hi=np.percentile(d,[1,99]); nb=int((hi-lo)/bw)
        if nb<30: continue
        h=np.histogram(d,nb,(lo,hi))[0].astype(float)
        k=np.ones(2*nb_side+1); k[nb_side]=0; k/=k.sum()
        loc=np.convolve(h,k,mode="same"); z=(h-loc)/np.sqrt(loc+1)
        z[:nb_side]=0; z[-nb_side:]=0
        j=np.argmax(z)
        if z[j]>best[0]: best=(z[j],n,lo+(j+.5)*bw+0)
    return best
if __name__=="__main__":
    for f in sys.argv[1:]:
        P=load(f); 
        if len(P)>8000: P=P[np.random.default_rng(0).choice(len(P),8000,replace=False)]
        z,n,off=score(P); c=P.mean(0)
        da_de=-n[1]/n[0]; da_ds=-n[2]/n[0]
        print(f"{f:22s} z={z:6.1f} normal=({n[0]:+.3f},{n[1]:+.3f},{n[2]:+.3f}) da/de={da_de:+.2f} da/dsini={da_ds:+.2f} a at centroid e,s = {c[0]+(off)/n[0]:.4f}  (family centroid a={c[0]:.3f} e={c[1]:.3f} s={c[2]:.3f})", flush=True)
