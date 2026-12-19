import numpy as np, glob, pathlib, multiprocessing as mp, json
from sphere_fit import load
import plane_search as ps
def work(f):
    P=load(f)
    if len(P)<1500: return None
    if len(P)>8000: P=P[np.random.default_rng(0).choice(len(P),8000,replace=False)]
    z,n,off=ps.score(P); c=P.mean(0)
    if n is None: return None
    return dict(file=pathlib.Path(f).stem,n=len(P),z=float(z),normal=n.tolist(),off=float(off),centroid=c.tolist(),
                ang=float(np.degrees(np.arccos(abs(n[0])))))
if __name__=="__main__":
    files=sorted(glob.glob(str(pathlib.Path(__file__).parent.parent/"output/catalog/*.csv")))
    with mp.Pool(20) as p: res=[r for r in p.map(work,files) if r]
    json.dump(res,open("data/proper/plane_census.json","w"))
    res.sort(key=lambda r:-r["z"])
    print("family, z, angle between plane normal and a_p axis (deg), normal")
    for r in res: print(f"{r['file']:24s} z={r['z']:5.1f} ang={r['ang']:5.1f} n=({r['normal'][0]:+.2f},{r['normal'][1]:+.2f},{r['normal'][2]:+.2f})")
