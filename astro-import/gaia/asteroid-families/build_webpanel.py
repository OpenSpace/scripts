"""Build the OpenSpace web panel (index.html) that toggles the asteroid-family datasets. Output: webpanel/, the user's webpanels folder and asteroid-family-explorer/webpanel."""
import json, re, shutil, pathlib, numpy as np
HERE = pathlib.Path(__file__).parent
UW = pathlib.Path("C:/OpenSpace/OpenSpaceData/user/webpanels/asteroid-families")
EXPLORER = pathlib.Path("C:/OpenSpace/OpenSpaceData/user/data/assets/asteroid-family-explorer")   # asset paths in META are relative to this folder
txt = (HERE/"output/combined/gaia-nesvorny-combined.asset").read_text(encoding="utf8")
fam = []
start = txt.index("local families = {")
blk = txt[start:txt.index("\n}\n", start)]
pat = re.compile(r'\{ id = "(\d+)", file = "[^"]+", name = "([^"]+)", tax = "([^"]*)", n = (\d+), region = "([^"]+)", color = \{ ([\d.]+), ([\d.]+), ([\d.]+) \}')
for line in blk.splitlines():
    m = pat.search(line)
    if not m: continue
    i, name, tax, n, region, r, g, b, = m.groups()
    fam.append(dict(id=i, name=name, tax=tax, n=int(n), region=region, color=[float(r), float(g), float(b)], label="label = true" in line))
gaia = []
for m in re.finditer(r'\{ id = "(\w+)", file = "[^"]+", name = "([^"]+)", color = \{ ([\d.]+), ([\d.]+), ([\d.]+) \}, n = (\d+)', txt[txt.index("local gaiaGroups"):]):
    i, name, r, g, b, n = m.groups(); gaia.append(dict(id=i, name=name, color=[float(r), float(g), float(b)], n=int(n)))
# a_p / sin i_p footprint of every group for the panel's map: centre plus a 2-sigma covariance ellipse of the central 90% of members
def footprint(csv):
    d = np.genfromtxt(csv, delimiter=",", skip_header=2, usecols=(3, 5))
    if d.ndim == 1: d = d.reshape(-1, 2)
    if len(d) == 0: return None
    if len(d) < 20:                                   # too few members for an ellipse: small fixed marker at the mean
        return dict(a=round(float(d[:, 0].mean()), 4), i=round(float(d[:, 1].mean()), 4), r1=0.012, r0=0.004, ang=0)
    lo, hi = np.percentile(d, 5, axis=0), np.percentile(d, 95, axis=0)
    d = d[((d >= lo) & (d <= hi)).all(axis=1)]
    c = np.cov(d.T); w, v = np.linalg.eigh(c)
    r = 2 * np.sqrt(np.maximum(w, 1e-12))
    ang = float(np.arctan2(v[1, 1], v[0, 1]))      # direction of the major axis in (a_p, sin i_p)
    return dict(a=round(float(d[:, 0].mean()), 4), i=round(float(d[:, 1].mean()), 4), r1=round(float(r[1]), 4), r0=round(float(r[0]), 4), ang=round(ang, 3))
CMB = HERE/"output/combined"
for f in fam:
    fn = re.search(r'id = "%s", file = "([^"]+)"' % f["id"], txt).group(1); f["fp"] = footprint(CMB/fn)
for g in gaia:
    fn = re.search(r'id = "%s", file = "([^"]+)"' % g["id"], txt[txt.index("local gaiaGroups"):]).group(1)
    g["fp"] = None if g["id"] == "Background" else footprint(CMB/fn)
print(len(fam), "families", len(gaia), "gaia groups", sum(f["label"] for f in fam), "with labels")
# overlays
res = [("7:2", 2.2551), ("17:5", 2.3019), ("16:5", 2.3979), ("19:6?", 2.4175), ("14:5", 2.6235), ("11:4", 2.6490), ("13:5", 2.7525), ("22:9", 2.8677),
       ("11:5", 3.0765), ("13:6", 3.1059), ("15:7", 3.1293), ("17:8", 3.1467), ("21:10", 3.1743), ("31:15", 3.2079)]
sheets = [s for s in json.load(open(HERE/"data/proper/wall_sheets.json")) if s["thick"] <= 0.0015]
cls = {"a": [], "e": [], "s": [], "o": []}
for i, s in enumerate(sheets, 1):
    n = s["normal"]; g = "a" if abs(n[0]) > .85 else "e" if abs(n[1]) > .85 else "s" if abs(n[2]) > .85 else "o"
    cls[g] += [f"SheetPlane{i}", f"SheetPlane{i}Label"]
CN = {"a": "constant a_p", "e": "constant e_p", "s": "constant sin i_p", "o": "oblique"}
overlays = [
  dict(group="Resonance planes (constant a_p)", asset=f"asteroid-family-resplanes/resonance-planes.asset",
       rows=[dict(label=f"{n} Jupiter resonance, a_p {a}", nodes=[f"ResPlane{k}", f"ResPlaneLabel{k}"]) for k, (n, a) in enumerate(res, 1)]),
  dict(group="Resonance rings (solar-system view, circles at a_p)", asset=f"asteroid-family-resrings/resonance-rings.asset",
       rows=[dict(label=f"{n} Jupiter resonance, a_p {a}", nodes=[f"ResonanceRing{k}", f"ResonanceRingLabel{k}"]) for k, (n, a) in enumerate(res, 1)]),
  dict(group="Resonance bands (solar-system view, filled annuli)", asset=f"asteroid-family-resbands/resonance-bands.asset",
       rows=[dict(label=f"{n} Jupiter resonance, a_p {a}", nodes=[f"ResonanceBand{k}"]) for k, (n, a) in enumerate(res, 1)]),
  dict(group="Sheet planes (fitted to thin dense sheets)", asset=f"asteroid-family-sheetplanes/sheet-planes.asset",
       rows=[dict(label=f"Sheet planes: {CN[g]} ({len(v)//2})", nodes=v) for g, v in cls.items()]),
  dict(group="Vesta wall spheres", asset=f"asteroid-family-wallspheres/wall-spheres.asset",
       rows=[dict(label=f"Sphere R = {r/1000} AU", nodes=[f"WallSphere{r}"]) for r in (120, 200, 300, 500)]),
  dict(group="a_p axis markers", asset=f"asteroid-family-markers/axis-markers.asset",
       rows=[dict(label="Planets (Earth, Mars, Jupiter)", nodes=["AxisMarkersPlanets"] + [f"AxisMarkersPlanetsLabel{i}" for i in (1, 2, 3)]),
             dict(label="Jupiter resonances (nominal)", nodes=["AxisMarkersResonances"] + [f"AxisMarkersResonancesLabel{i}" for i in range(1, 7)])]),
  dict(group="Phocaea streak fits", asset=f"asteroid-family-phocaeafits/phocaea-fits.asset",
       rows=[dict(label="Plane fit", nodes=["PhocaeaFitPlane"]), dict(label="Cylinder fit (R 0.82 AU)", nodes=["PhocaeaFitCylinder"]), dict(label="Quadric (saddle) fit", nodes=["PhocaeaFitSaddle"])]),
]
meta = dict(families=fam, gaia=gaia,
            rubin=[dict(id="Numbered", name="Rubin-observed numbered", n=180698, color=[.3, .85, .95]), dict(id="Unnumbered", name="Rubin-observed unnumbered", n=57620, color=[1, .75, .3])],
            overlays=overlays,
            assets=dict(ptsGaia="asteroid-family-points-gaia/asteroid-family-points-gaia.asset", ptsNes="asteroid-family-points-nesvorny/asteroid-family-points-nesvorny.asset", orbGaia="gaia-asteroid-families/asteroid-families.asset", orbNes="asteroid-family-catalog-orbits/asteroid-family-catalog-orbits.asset", rubin="rubin-observed-asteroids/rubin-observed-asteroids.asset"))
html = (HERE/"webpanel_template.html").read_text(encoding="utf8").replace("/*META*/null", json.dumps(meta, separators=(",", ":")))
for d in (HERE/"webpanel", UW, EXPLORER/"webpanel"):
    d.mkdir(parents=True, exist_ok=True); (d/"index.html").write_text(html, encoding="utf8")
    shutil.copy("C:/OpenSpace/OpenSpaceData/user/webpanels/demo/openspace-api.js", d/"openspace-api.js")
print("wrote", UW/"index.html", len(html)//1024, "KB")
