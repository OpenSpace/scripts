import numpy as np, sys
from sphere_fit import *
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
VK = 29.78*0 + 1  # keep in AU-like units; multiply by n*a ~ v scale later
def scaled(P, a0=2.36):  # velocity-space metric (units of orbital velocity ~ 19-20 km/s at 2.36 AU)
    return np.c_[P[:,0]/a0*np.sqrt(1.25), P[:,1]*np.sqrt(2), P[:,2]*np.sqrt(2)]
def vkms(P, a0=2.36):  # v_orb = 29.78/sqrt(a) km/s
    return scaled(P,a0)*29.78/np.sqrt(a0)
P = load("1001_vesta.csv"); lab,o = comps(P); clump=lab==o[1]; body=lab==o[0]
S = vkms(P)
# 1) sphere fit in velocity metric to clump / wall
for nm,M in (("clump",S[clump]),("body",S[body])):
    c,r,res = sphere(M); print(nm, "centre(km/s)",np.round(c,1),"R",round(r,1),"rms",round(res.std(),3))
tb = cKDTree(S[body]); d,_ = tb.query(S[clump]); 
# 2) distance from parent 4 Vesta
par = vkms(np.array([[2.36151, 0.099452, 0.111023]]))[0]
for nm,m in (("clump",clump),("body",body)):
    dd = np.linalg.norm(S[m]-par,axis=1); print(nm,"dist from Vesta km/s: min %.0f p5 %.0f med %.0f p95 %.0f max %.0f"%(dd.min(),*np.percentile(dd,[5,50,95]),dd.max()))
# radial histogram around Vesta
fig,ax = plt.subplots(1,3,figsize=(17,5))
bins = np.arange(0,1500,10)
db = np.linalg.norm(S[body]-par,axis=1); dc = np.linalg.norm(S[clump]-par,axis=1)
ax[0].hist(db,bins,color="g",alpha=.6,label="body"); ax[0].hist(dc,bins,color="r",alpha=.8,label="clump"); ax[0].legend(); ax[0].set_xlabel("v distance from (4) Vesta [km/s]")
# 3) find parameter-space center that gives most sharply peaked radial distribution for the whole family -> scan centres in plane of a_p,e_p
ax[1].scatter(P[body,0],P[body,2],s=1,c="g"); ax[1].scatter(P[clump,0],P[clump,2],s=2,c="r"); ax[1].set_xlabel("a_p"); ax[1].set_ylabel("sin i_p")
th=np.linspace(0,2*np.pi,200)
# circles of constant v in (a,sini) slice through Vesta
for v in (200,300,400,500,600):
    # ellipse in plane e=e_vesta: a: 1.25*(da/a0)^2*vo^2 ; vo=29.78/sqrt(2.36)
    vo=29.78/np.sqrt(2.36); ra=v/vo/np.sqrt(1.25)*2.36; rs=v/vo/np.sqrt(2)
    ax[1].plot(2.36151+ra*np.cos(th),0.111023+rs*np.sin(th),"k",lw=.5)
ax[1].set_xlim(2.1,2.55); ax[1].set_ylim(0.07,0.16)
ax[2].scatter(P[body,0],P[body,1],s=1,c="g"); ax[2].scatter(P[clump,0],P[clump,1],s=2,c="r"); ax[2].set_xlabel("a_p"); ax[2].set_ylabel("e_p"); ax[2].set_xlim(2.1,2.55)
plt.tight_layout(); plt.savefig("data/proper/vesta_spheres.png",dpi=90)
