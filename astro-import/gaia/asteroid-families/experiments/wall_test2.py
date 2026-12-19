import numpy as np, glob, pathlib, collections
from sphere_fit import *
from joint_sphere import wall
V,_=wall("1001_vesta.csv"); F,_=wall("1002_flora.csv"); c0,n,_=plane(np.r_[V,F])
D=[];FAM=[];AA=[]
for f in sorted(glob.glob(str(HERE/"output/catalog/*.csv"))):
    P=load(f); D.append((P-c0)@n); AA.append(P); FAM+= [pathlib.Path(f).stem]*len(P)
d=np.concatenate(D); A=np.vstack(AA); FAM=np.array(FAM)
# sharpness: members in [-0.0095,-0.0085) vs [-0.0085,-0.0075)
lo=(d>=-0.0095)&(d<-0.0085); hi=(d>=-0.0085)&(d<-0.0075)
print("catalog lo/hi",lo.sum(),hi.sum())
cnt_lo=collections.Counter(FAM[lo]); cnt_hi=collections.Counter(FAM[hi])
print("families in the pile just inside the edge (d -0.0085..-0.0075):")
for k,v in cnt_hi.most_common(12): print(f"  {k:26s} hi={v:5d} lo={cnt_lo.get(k,0):4d}  a_p range {A[(FAM==k)&hi][:,0].min():.3f}-{A[(FAM==k)&hi][:,0].max():.3f}")
# edge location per family: fraction of its members with d<-0.0085 (outside) among those within |d|<0.03
for k in [k for k,_ in cnt_hi.most_common(8)]:
    m=(FAM==k)&(abs(d)<0.03); dd=d[m]
    h,_=np.histogram(dd,np.arange(-0.03,0.0301,0.0015)); print(k,"counts per 0.0015 bins from -0.03:",h.tolist())
