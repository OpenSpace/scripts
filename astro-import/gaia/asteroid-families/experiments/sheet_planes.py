"""Plane wireframes aligned with the thin dense sheets found by wall_sheets.py (centre, normal, in-plane extent padded)."""
import json, numpy as np, pathlib
from sphere_fit import load
HERE = pathlib.Path(__file__).parent.parent; AU = 149597870.7
out = HERE/"output/sheetplanes"; out.mkdir(parents=True, exist_ok=True)
sheets = [s for s in json.load(open(HERE/"data/proper/wall_sheets.json")) if s["thick"] <= 0.0015]  # thin sheets only
GROUPS = {"a": ("Constant a_p", (0.3, 0.9, 1.0)), "e": ("Constant e_p", (0.4, 1.0, 0.5)), "s": ("Constant sin i_p", (1.0, 0.8, 0.2)), "o": ("Oblique", (1.0, 0.5, 0.3))}
items = []
fam = {}
def slab_fit(r):
    """Quadric height field w(u,v) over a thin slab of family members around the sheet; returns (k, plane_rms, quad_rms, ranges)."""
    P = fam.setdefault(r["file"], load(HERE/"output/catalog"/(r["file"]+".csv")))
    c = np.array(r["centre"]); n = np.array(r["normal"]); u = np.array(r["u"]); v = np.array(r["v"])
    ur, vr = r["urange"], r["vrange"]; pu0, pv0 = (ur[0]+ur[1])/2, (vr[0]+vr[1])/2
    hu, hv = max((ur[1]-ur[0])*0.65, 0.02), max((vr[1]-vr[0])*0.65, 0.02)
    d = (P-c)@n; pu = (P-c)@u-pu0; pv = (P-c)@v-pv0
    m = (abs(d) < 0.0012) & (abs(pu) < hu) & (abs(pv) < hv)
    if m.sum() < 40: return None
    X = np.c_[pu[m], pv[m]]; w = d[m]
    A = np.c_[np.ones(len(X)), X, X[:, 0]**2, X[:, 0]*X[:, 1], X[:, 1]**2]
    for _ in range(4):
        k = np.linalg.lstsq(A, w, rcond=None)[0]; res = w-A@k; keep = abs(res) < 2.5*res.std()+1e-9
        A, w, X = A[keep], w[keep], X[keep]
    kq = np.linalg.lstsq(A, w, rcond=None)[0]; kp = np.linalg.lstsq(A[:, :3], w, rcond=None)[0]
    return kq, (w-A[:, :3]@kp).std(), (w-A@kq).std(), (pu0, pv0)
nc = 0
for i, r in enumerate(sheets, 1):
    n = np.array(r["normal"]); c = np.array(r["centre"]); u = np.array(r["u"]); v = np.array(r["v"])
    g = "a" if abs(n[0]) > .85 else "e" if abs(n[1]) > .85 else "s" if abs(n[2]) > .85 else "o"
    cu, cv = np.mean(r["urange"]), np.mean(r["vrange"]); hu = max(1.5*(r["urange"][1]-r["urange"][0])/2, 0.03); hv = max(1.5*(r["vrange"][1]-r["vrange"][0])/2, 0.03)
    ctr = c + cu*u + cv*v
    pts = []
    sf = slab_fit(r)
    curved = sf is not None and sf[2] < 0.7*sf[1]
    if curved:
        kq, _, _, (pu0, pv0) = sf; nc += 1
        base = c + pu0*u + pv0*v; hu, hv = max(hu, 0.03)*0.85, max(hv, 0.03)*0.85   # curved patch: stay close to the fitted data
        W = lambda a, b: base + a*u + b*v + (kq[0]+kq[1]*a+kq[2]*b+kq[3]*a*a+kq[4]*a*b+kq[5]*b*b)*n
        ctr = W(0, 0)
    else:
        W = lambda a, b: ctr + a*u + b*v
    for a in np.linspace(-hu, hu, 7): pts += [W(a, b) for b in np.linspace(-hv, hv, 100)]
    for b in np.linspace(-hv, hv, 7): pts += [W(a, b) for a in np.linspace(-hu, hu, 100)]
    np.savetxt(out/f"sp_{i:02d}.csv", np.array(pts)*AU, delimiter=",", header="x,y,z", comments="", fmt="%.1f")
    nm = r["file"].split("_", 1)[1].title()
    items.append(dict(i=i, g=g, label=f"{nm} ({r['n']})" + (" curved" if curved else ""), pos=ctr.tolist()))
rows = ",\n".join(f'  {{ file = "sp_{t["i"]:02d}.csv", g = "{t["g"]}", label = "{t["label"]}", pos = {{ {t["pos"][0]:.4f}, {t["pos"][1]:.4f}, {t["pos"][2]:.4f} }} }}' for t in items)
gl = ",\n".join(f'  {k} = {{ name = "{v[0]}", color = {{ {v[1][0]}, {v[1][1]}, {v[1][2]} }} }}' for k, v in GROUPS.items())
asset = '''-- Planes aligned with the thin dense sheets (walls/streaks) found by wall_sheets.py in each family: centre, normal and extent fitted to the
-- sheet, drawn about 1.5x larger. Groups by normal: constant a_p, constant e_p, constant sin i_p, oblique. Label shows family and sheet size.
local groups = {
@GL@
}
local planes = {
@ROWS@
}
local AU = 149597870.7e3
local nodes, byGroup = {}, { a = {}, e = {}, s = {}, o = {} }
for i, p in ipairs(planes) do
  local id = "SheetPlane" .. i
  table.insert(nodes, { Identifier = id, Parent = "CombinedFamilyCatalog",
    Renderable = { Type = "RenderablePointCloud", File = asset.resource(p.file), Unit = "Km", Opacity = 0.6,
      Coloring = { FixedColor = groups[p.g].color }, SizeSettings = { ScaleFactor = 0.8, ScaleExponent = 8.4 } },
    GUI = { Name = p.label, Path = "/Asteroid Families/Sheet Planes/" .. groups[p.g].name } })
  table.insert(nodes, { Identifier = id .. "Label", Parent = "CombinedFamilyCatalog",
    Transform = { Translation = { Type = "StaticTranslation", Position = { p.pos[1] * AU, p.pos[2] * AU, p.pos[3] * AU } } },
    Renderable = { Type = "RenderableLabel", Text = p.label, FontSize = 70.0, Size = 6.0, MinMaxSize = { 1, 100 },
      BlendMode = "Additive", OrientationOption = "Camera View Direction", Color = groups[p.g].color },
    GUI = { Name = p.label .. " label", Path = "/Asteroid Families/Sheet Planes/" .. groups[p.g].name, Focusable = false } })
  table.insert(byGroup[p.g], "'" .. id .. "'"); table.insert(byGroup[p.g], "'" .. id .. "Label'")
end
local function cmd(ids, v)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(v) .. ") end"
end
local actionIds = {}
local function reg(id, name, ids, v)
  openspace.action.registerAction({ Identifier = id, Name = name, Command = cmd(ids, v), GuiPath = "/Asteroid Families/Sheet Planes", IsLocal = true })
  table.insert(actionIds, id)
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for k, g in pairs(groups) do
    reg("sheetplanes." .. k .. ".show", "Show " .. g.name .. " sheet planes", byGroup[k], true)
    reg("sheetplanes." .. k .. ".hide", "Hide " .. g.name .. " sheet planes", byGroup[k], false)
  end
end)
asset.onDeinitialize(function()
  for _, id in ipairs(actionIds) do openspace.action.removeAction(id) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@GL@", gl).replace("@ROWS@", rows)
(out/"sheet-planes.asset").write_text(asset)
print(nc, "curved of", len(items)); print(len(items), "planes", {k: sum(t["g"] == k for t in items) for k in GROUPS})
