import numpy as np, json, sys
from sheets import *
from scipy.optimize import least_squares
P=load("4001_phocaea.csv")
S=json.load(open("data/proper/wall_sheets.json")); r=[x for x in S if "phocaea" in x["file"]][0]
c=np.array(r["centre"]); n=np.array(r["normal"]); u=np.array(r["u"]); v=np.array(r["v"])
# slab selection around streak 1
def frame(c,n):
    u=np.cross(n,[1,0,0]); u/=np.linalg.norm(u); v=np.cross(n,u); return u,v
for it in range(4):
    u,v=frame(c,n); d=(P-c)@n; pu=(P-c)@u; pv=(P-c)@v
    m=(abs(d)<0.0012)&(abs(pu)<0.08)&(abs(pv)<0.06)
    Q=P[m]; c=Q.mean(0); uu,s,vt=np.linalg.svd(Q-c,full_matrices=False); n=vt[2]
print("slab points",m.sum(),"extent sv",np.round(s/np.sqrt(len(Q)),4))
u,v=frame(c,n); X=np.c_[(Q-c)@u,(Q-c)@v]; w=(Q-c)@n
# robust quadric height field: w = k0 + k1 u + k2 v + k3 u^2 + k4 uv + k5 v^2
A=np.c_[np.ones(len(X)),X[:,0],X[:,1],X[:,0]**2,X[:,0]*X[:,1],X[:,1]**2]
for _ in range(5):
    k=np.linalg.lstsq(A,w,rcond=None)[0]; res=w-A@k; keep=abs(res)<2.5*res.std(); A,w,X,Q=A[keep],w[keep],X[keep],Q[keep]
res=w-A@k; print("quadric rms %.5f  (kept %d)"%(res.std(),len(w)))
H=np.array([[2*k[3],k[4]],[k[4],2*k[5]]]); ev,evec=np.linalg.eigh(H)
print("principal curvatures (1/AU):",np.round(ev,3),"-> radii (AU):",[round(1/abs(e),3) if abs(e)>1e-6 else "flat" for e in ev], "directions in (u,v):",np.round(evec.T,2).tolist())
pl=np.linalg.lstsq(A[:,:3],w,rcond=None)[0]; print("plane rms %.5f"%(w-A[:,:3]@pl).std())
cs,R,rs=sphere(Q); print("sphere R=%.3f centre=%s rms=%.5f"%(R,np.round(cs,3),rs.std()))
print("sphere centre relative to sheet centre along normal %.3f, in-plane (u,v) %.3f %.3f"%((cs-c)@n,(cs-c)@u,(cs-c)@v))
# cylinder fit: axis direction free: fit by sweeping axis angle in plane
best=None
for th in np.linspace(0,np.pi,181):
    a=np.cos(th)*u+np.sin(th)*v; B=np.c_[Q-c-((Q-c)@a)[:,None]*a]  # project out axis
    cc,Rr,rr=None,None,None
    q=B; Aa=np.c_[2*q,np.ones(len(q))]; sol=np.linalg.lstsq(Aa,(q**2).sum(1),rcond=None)[0]; cen=sol[:3]; Rr=np.sqrt(max(sol[3]+cen@cen,0)); rr=np.linalg.norm(q-cen,axis=1)-Rr
    if best is None or rr.std()<best[0]: best=(rr.std(),th,Rr,cen)
print("cylinder best: rms %.5f axis angle %.0f deg in-plane  R=%.3f"%(best[0],np.degrees(best[1]),best[2]))
np.save("data/proper/phocaea_streak_pts.npy",Q)
