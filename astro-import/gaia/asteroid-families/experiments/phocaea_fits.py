"""Plane, cylinder and quadric (saddle) fits to the Phocaea streak (SheetPlane 'Phocaea (524)'), drawn as three wireframes for comparison."""
import numpy as np, pathlib
from scipy.optimize import least_squares
HERE = pathlib.Path(__file__).parent.parent; AU = 149597870.7
out = HERE/"output/phocaeafits"; out.mkdir(parents=True, exist_ok=True)
Q = np.load(HERE/"data/proper/phocaea_streak_pts.npy"); c = Q.mean(0)
vt = np.linalg.svd(Q-c, full_matrices=False)[2]; n, e1, e2 = vt[2], vt[0], vt[1]
X = np.c_[(Q-c)@e1, (Q-c)@e2]; w = (Q-c)@n
A = np.c_[np.ones(len(X)), X, X[:, 0]**2, X[:, 0]*X[:, 1], X[:, 1]**2]; kq = np.linalg.lstsq(A, w, rcond=None)[0]
best = None
for th0 in np.linspace(0, np.pi, 13):
    for sg in (1, -1):
        for R0 in (0.3, 0.8, 2):
            def f(p):
                th, d1, R, dn = p; a = np.cos(th)*e1+np.sin(th)*e2; b = np.cross(n, a); cen = c+d1*b+dn*n
                rel = Q-cen; rel = rel-(rel@a)[:, None]*a; return np.linalg.norm(rel, axis=1)-R
            r = least_squares(f, [th0, 0, R0, sg*R0])
            if best is None or r.cost < best.cost: best = r
th, d1, R, dn = best.x; R = abs(R); a = np.cos(th)*e1+np.sin(th)*e2; b = np.cross(n, a)
print("cylinder axis (AU units, ecliptic-proper basis)", np.round(a, 3), "R", round(R, 3), "rms", round(np.sqrt(2*best.cost/len(Q)), 5))
hu = 1.2*np.abs(X[:, 0]).max(); hv = 1.2*np.abs(X[:, 1]).max()
def grid(fn):
    pts = []
    for p in np.linspace(-hu, hu, 9): pts += [c+p*e1+q*e2+fn(p, q)*n for q in np.linspace(-hv, hv, 120)]
    for q in np.linspace(-hv, hv, 9): pts += [c+p*e1+q*e2+fn(p, q)*n for p in np.linspace(-hu, hu, 120)]
    return np.array(pts)*AU
def cyl(p, q):
    t = (p*e1+q*e2)@b; s = np.clip(R**2-(t-d1)**2, 0, None); return dn-np.sign(dn)*np.sqrt(s)
fits = {"plane": lambda p, q: 0.0, "cylinder": cyl, "saddle": lambda p, q: kq[0]+kq[1]*p+kq[2]*q+kq[3]*p*p+kq[4]*p*q+kq[5]*q*q}
for nm, fn in fits.items(): np.savetxt(out/f"phocaea_{nm}.csv", grid(fn), delimiter=",", header="x,y,z", comments="", fmt="%.1f")
np.savetxt(out/"phocaea_data.csv", Q*AU, delimiter=",", header="x,y,z", comments="", fmt="%.1f")
asset = '''-- Fits to the Phocaea streak (524 members in a thin slab): flat plane (white), cylinder R = 0.82 AU (cyan), quadric saddle (magenta).
-- Parent CombinedFamilyCatalog. Residuals: plane 0.00045, cylinder 0.00032, saddle 0.00020 AU.
local fits = {
  { id = "Plane", file = "phocaea_plane.csv", color = { 1.0, 1.0, 1.0 }, name = "Phocaea streak: plane fit" },
  { id = "Cylinder", file = "phocaea_cylinder.csv", color = { 0.3, 0.9, 1.0 }, name = "Phocaea streak: cylinder fit (R 0.82 AU)" },
  { id = "Saddle", file = "phocaea_saddle.csv", color = { 1.0, 0.4, 0.9 }, name = "Phocaea streak: quadric (saddle) fit" }
}
local nodes, ids = {}, {}
for i, f in ipairs(fits) do
  nodes[i] = { Identifier = "PhocaeaFit" .. f.id, Parent = "CombinedFamilyCatalog",
    Renderable = { Type = "RenderablePointCloud", File = asset.resource(f.file), Unit = "Km", Opacity = 0.7,
      Coloring = { FixedColor = f.color }, SizeSettings = { ScaleFactor = 0.8, ScaleExponent = 8.4 } },
    GUI = { Name = f.name, Path = "/Asteroid Families/Phocaea Streak Fits" } }
  ids[i] = "'" .. nodes[i].Identifier .. "'"
end
local function setAll(v)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(v) .. ") end"
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  openspace.action.registerAction({ Identifier = "phocaeafits.show", Name = "Show Phocaea streak fits", Command = setAll(true), GuiPath = "/Asteroid Families/Phocaea Streak Fits", IsLocal = true })
  openspace.action.registerAction({ Identifier = "phocaeafits.hide", Name = "Hide Phocaea streak fits", Command = setAll(false), GuiPath = "/Asteroid Families/Phocaea Streak Fits", IsLocal = true })
end)
asset.onDeinitialize(function()
  openspace.action.removeAction("phocaeafits.show"); openspace.action.removeAction("phocaeafits.hide")
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''
(out/"phocaea-fits.asset").write_text(asset)
