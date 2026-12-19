import numpy as np, glob, pathlib, json, multiprocessing as mp
from sheets import sheets, load
def work(f):
    P = load(f)
    if len(P) < 800: return []
    out = []; found = []
    for pct in (94, 90, 86, 82):          # several density cuts: fainter, shorter sheets only separate at lower thresholds
        found += sheets(P, k=8, pct=pct, minpts=40)
    keep = []
    for s in sorted(found, key=lambda s: -s["n"]):   # drop duplicates (same place and orientation), keep the larger
        if all(np.linalg.norm(s["centre"]-t["centre"]) > 0.012 or abs(s["normal"] @ t["normal"]) < 0.985 for t in keep): keep.append(s)
    for s in keep[:8]:
        Q = s["pts"]; c = s["centre"]; n = s["normal"]
        u = np.cross(n, [1, 0, 0] if abs(n[0]) < .9 else [0, 1, 0]); u /= np.linalg.norm(u); v = np.cross(n, u)
        pu, pv = (Q-c)@u, (Q-c)@v
        out.append(dict(file=pathlib.Path(f).stem, n=s["n"], centre=c.tolist(), normal=n.tolist(), u=u.tolist(), v=v.tolist(),
                        urange=[float(pu.min()), float(pu.max())], vrange=[float(pv.min()), float(pv.max())],
                        thick=float(s["thick"]), plane_rms=float(s["plane_rms"]), sph_rms=float(s["sph_rms"]), sph_R=float(s["sph_R"])))
    return out
if __name__ == "__main__":
    files = sorted(glob.glob(str(pathlib.Path(__file__).parent.parent/"output/catalog/*.csv")))
    with mp.Pool(20) as p: res = [s for r in p.map(work, files) for s in r]
    json.dump(res, open("data/proper/wall_sheets.json", "w"))
    print(len(res), "sheets in", len({r['file'] for r in res}), "families")
    ang = lambda n: np.degrees(np.arccos(abs(n[0])))
    for r in res:
        print(f"{r['file']:22s} n={r['n']:4d} normal=({r['normal'][0]:+.2f},{r['normal'][1]:+.2f},{r['normal'][2]:+.2f}) angle-to-a_p-axis={ang(r['normal']):4.0f}  size={r['urange'][1]-r['urange'][0]:.3f}x{r['vrange'][1]-r['vrange'][0]:.3f} thick={r['thick']:.4f} sphere/plane rms={r['sph_rms']/r['plane_rms']:.2f} R={r['sph_R']:.2f}")
