"""Measure centre and width of each resonance gap/ridge: stack per-family density profiles in a_p (each normalised by its local level) and fit a Gaussian."""
import numpy as np, glob, json, pathlib
from scipy.optimize import curve_fit
from sphere_fit import load
HERE = pathlib.Path(__file__).parent.parent
RES = [("7:2", 2.2551), ("17:5", 2.3019), ("16:5", 2.3979), ("19:6?", 2.4175), ("14:5", 2.6235), ("11:4", 2.6490), ("13:5", 2.7525),
       ("22:9", 2.8677), ("11:5", 3.0765), ("13:6", 3.1059), ("15:7", 3.1293), ("17:8", 3.1467), ("21:10", 3.1743), ("31:15", 3.2079)]
files = sorted(glob.glob(str(HERE/"output/catalog/*.csv"))); A = [load(f)[:, 0] for f in files]
BW, HALF = 0.0003, 0.03
edges = np.arange(-HALF, HALF+BW, BW); ctr = (edges[:-1]+edges[1:])/2
BW, HALF = 0.0002, 0.014
edges = np.arange(-HALF, HALF+BW, BW); ctr = (edges[:-1]+edges[1:])/2
def model(x, amp, mu, sig, b0, b1, b2): return (b0 + b1*x/HALF + b2*(x/HALF)**2) * (1 + amp*np.exp(-0.5*((x-mu)/sig)**2))
out = []
for name, a0 in RES:
    num = np.zeros(len(ctr)); nfam = 0
    for a in A:
        h = np.histogram(a-a0, edges)[0].astype(float)
        far = abs(ctr) > 0.004
        if h[far].sum() < 300: continue
        num += h/h[far].mean(); nfam += 1
    if nfam == 0: continue
    prof = num/nfam; best = None
    for amp0 in (-0.7, 0.7):
        for sig0 in (0.0004, 0.001, 0.002):
            try:
                p, cov = curve_fit(model, ctr, prof, p0=[amp0, 0, sig0, 1, 0, 0], bounds=([-0.99, -0.003, 0.00008, 0, -5, -5], [8, 0.003, 0.004, 5, 5, 5]), maxfev=20000)
                r = np.sum((prof-model(ctr, *p))**2)
                if best is None or r < best[0]: best = (r, p, np.sqrt(np.diag(cov)))
            except Exception as e: pass
    if best is None: print(name, "fit failed"); continue
    amp, mu, sig, *_ = best[1]; err = best[2]
    out.append(dict(name=name, a_nominal=a0, a_fit=a0+mu, sigma=sig, fwhm=2.355*sig, amp=amp, families=nfam, sigma_err=float(err[2])))
    print(f"{name:6s} a={a0:.4f}->{a0+mu:.4f}  {'dip ' if amp<0 else 'ridge'} amp={amp:+.2f}  sigma={sig*1000:.2f}+-{err[2]*1000:.2f}e-3 AU  FWHM={2.355*sig*1000:.2f}e-3 AU  families={nfam}")
json.dump(out, open(HERE/"data/proper/resonance_widths.json", "w"), indent=1)
