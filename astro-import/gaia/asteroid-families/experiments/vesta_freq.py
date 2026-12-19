import csv, sys, numpy as np, matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
name = sys.argv[1]
r = list(csv.DictReader(open(f"data/proper/{name}_result.csv")))
f = lambda k: np.array([float(x[k]) for x in r])
grp = np.array([x["family"] for x in r])
a, e, s_i = f("a_p"), f("e_p"), f("sin_ip_a"); g, s = f("g_arcsec_yr"), f("s_arcsec_yr")
G6, S6 = 28.22, -26.337
z1 = g + s - (G6 + S6)
for lab in sorted(set(grp)):
    m = grp == lab
    print(f"{lab:6s} n={m.sum():4d}  g median {np.median(g[m]):7.2f} [{np.percentile(g[m],5):.1f},{np.percentile(g[m],95):.1f}]   s median {np.median(s[m]):7.2f} [{np.percentile(s[m],5):.1f},{np.percentile(s[m],95):.1f}]   "
          f"|g-g6| min {np.abs(g[m]-G6).min():.2f}  |s-s6| min {np.abs(s[m]-S6).min():.2f}  |z1| min {np.abs(z1[m]).min():.2f}")
fig, ax = plt.subplots(2, 3, figsize=(17, 9))
cols = {"clump": "crimson", "body": "tab:blue"}
for lab in sorted(set(grp)):
    m = grp == lab; c = cols.get(lab, None)
    for a_, x, y in ((ax[0,0], a, g), (ax[0,1], a, s), (ax[0,2], a, z1), (ax[1,0], e, g), (ax[1,1], s_i, s), (ax[1,2], a, s_i)):
        a_.scatter(x[m], y[m], s=4, c=c, label=lab, alpha=.6)
for a_, t, yl, ref in ((ax[0,0], "a_p vs g", "g (\"/yr)", G6), (ax[0,1], "a_p vs s", "s (\"/yr)", S6), (ax[0,2], "a_p vs g+s-g6-s6 (z1)", "\"/yr", 0)):
    a_.set_title(t); a_.set_xlabel("a_p"); a_.set_ylabel(yl); a_.axhline(ref, c="k", lw=.8)
ax[1,0].set_title("e_p vs g"); ax[1,0].set_xlabel("e_p"); ax[1,0].axhline(G6, c="k", lw=.8)
ax[1,1].set_title("sin i_p vs s"); ax[1,1].set_xlabel("sin i_p"); ax[1,1].axhline(S6, c="k", lw=.8)
ax[1,2].set_title("a_p vs sin i_p"); ax[1,2].set_xlabel("a_p")
ax[0,0].legend(); plt.tight_layout(); plt.savefig(f"data/proper/{name}_freq.png", dpi=60)
