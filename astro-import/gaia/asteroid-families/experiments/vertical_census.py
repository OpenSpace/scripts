import numpy as np, glob, pathlib
from sphere_fit import load
AJ=5.2044; BW=0.0006
files=sorted(glob.glob(str(HERE:=pathlib.Path(__file__).parent.parent) .__str__()+"/output/catalog/*.csv"))
edges=np.arange(1.8,3.8,BW); ctr=(edges[:-1]+edges[1:])/2
votes=np.zeros(len(ctr)); vd=np.zeros(len(ctr)); vp=np.zeros(len(ctr)); tot=0
k=np.ones(21); k[10]=0; k/=k.sum()
for f in files:
    P=load(f)
    if len(P)<1500: continue
    h=np.histogram(P[:,0],edges)[0].astype(float)
    loc=np.convolve(h,k,mode="same"); z=(h-loc)/np.sqrt(loc+3)
    inrange=(loc>6)                       # only where the family has enough density
    tot+=1
    vp+= (z>4)&inrange; vd+=(z<-3.5)&inrange; votes+=inrange
print("families used",tot)
# smooth votes over +-0.001
def sm(x): return np.convolve(x,np.ones(3),mode="same")
sd,sp=sm(vd),sm(vp)
for name,s in (("DIPS",sd),("SPIKES",sp)):
    print(name,"- a_p positions where >=3 families coincide")
    done=[]
    for j in np.argsort(-s):
        if s[j]<3: break
        if any(abs(ctr[j]-c)<0.004 for c in done): continue
        done.append(ctr[j])
        r=(ctr[j]/AJ)**1.5; best=min(((abs(AJ*(q/p)**(2/3)-ctr[j]),p,q) for p in range(2,40) for q in range(1,p) if np.gcd(p,q)==1))
        print(f"  a_p={ctr[j]:.4f} families={int(s[j])}  nearest J resonance {best[1]}:{best[2]} at {AJ*(best[2]/best[1])**(2/3):.4f}")
