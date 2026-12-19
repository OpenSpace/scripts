"""Wireframe planes for the tilted (non constant-a_p) features found by plane_census.py, in three groups: constant e_p, constant sin i_p, oblique."""
import json, numpy as np, pathlib
from sphere_fit import load
HERE = pathlib.Path(__file__).parent.parent; AU = 149597870.7
out = HERE/"output/tiltedplanes"; out.mkdir(parents=True, exist_ok=True)
census = [r for r in json.load(open(HERE/"data/proper/plane_census.json")) if r["z"] >= 8 and r["ang"] > 10]
files = {p.stem: p for p in (HERE/"output/catalog").glob("*.csv")}
GROUPS = {"e": ("Constant e_p", (0.4, 1.0, 0.5)), "s": ("Constant sin i_p", (1.0, 0.8, 0.2)), "o": ("Oblique", (1.0, 0.5, 0.3))}
items = []
for r in census:
    n = np.array(r["normal"]); c = np.array(r["centroid"]); P = load(files[r["file"]])
    foot = c + r["off"]*n
    g = "e" if abs(n[1]) > 0.85 else "s" if abs(n[2]) > 0.85 else "o"
    u = np.cross(n, [1, 0, 0] if abs(n[0]) < 0.9 else [0, 1, 0]); u /= np.linalg.norm(u); v = np.cross(n, u)
    pu, pv = (P-foot)@u, (P-foot)@v
    lu, hu = np.percentile(pu, [1, 99]); lv, hv = np.percentile(pv, [1, 99])
    pad_u, pad_v = 0.2*(hu-lu), 0.2*(hv-lv); lu, hu, lv, hv = lu-pad_u, hu+pad_u, lv-pad_v, hv+pad_v
    pts = []
    for a in np.linspace(lu, hu, 7): pts += [foot+a*u+b*v for b in np.linspace(lv, hv, 120)]
    for b in np.linspace(lv, hv, 7): pts += [foot+a*u+b*v for a in np.linspace(lu, hu, 120)]
    W = np.array(pts)*AU
    key = r["file"]; np.savetxt(out/f"tp_{key}.csv", W, delimiter=",", header="x,y,z", comments="", fmt="%.1f")
    val = foot[1] if g == "e" else foot[2] if g == "s" else foot[0]
    nm = key.split("_", 1)[1].title()
    lab = f"{nm}: " + (f"e={foot[1]:.3f}" if g == "e" else f"sin i={foot[2]:.3f}" if g == "s" else f"oblique n=({n[0]:+.2f},{n[1]:+.2f},{n[2]:+.2f})")
    items.append(dict(file=key, g=g, label=lab, pos=[float(x) for x in foot], z=r["z"]))
    print(g, lab, "z=%.0f" % r["z"])
rows = ",\n".join(f'  {{ file = "tp_{i["file"]}.csv", g = "{i["g"]}", label = "{i["label"]}", pos = {{ {i["pos"][0]:.4f}, {i["pos"][1]:.4f}, {i["pos"][2]:.4f} }} }}' for i in items)
gl = ",\n".join(f'  {k} = {{ name = "{v[0]}", color = {{ {v[1][0]}, {v[1][1]}, {v[1][2]} }} }}' for k, v in GROUPS.items())
asset = '''-- Planes found by plane_census.py (tilted features, z >= 8, more than 10 degrees from a constant-a_p plane), in the chart's coordinates.
-- Grouped as constant e_p (normal along e), constant sin i_p (normal along sin i) and oblique. Parent CombinedFamilyCatalog.
local groups = {
@GL@
}
local planes = {
@ROWS@
}
local AU = 149597870.7e3
local nodes, byGroup = {}, { e = {}, s = {}, o = {} }
for i, p in ipairs(planes) do
  local id = "TiltPlane" .. i
  table.insert(nodes, { Identifier = id, Parent = "CombinedFamilyCatalog",
    Renderable = { Type = "RenderablePointCloud", File = asset.resource(p.file), Unit = "Km", Opacity = 0.6,
      Coloring = { FixedColor = groups[p.g].color }, SizeSettings = { ScaleFactor = 0.8, ScaleExponent = 8.4 } },
    GUI = { Name = p.label, Path = "/Asteroid Families/Tilted Planes/" .. groups[p.g].name } })
  table.insert(nodes, { Identifier = id .. "Label", Parent = "CombinedFamilyCatalog",
    Transform = { Translation = { Type = "StaticTranslation", Position = { p.pos[1] * AU, p.pos[2] * AU, p.pos[3] * AU } } },
    Renderable = { Type = "RenderableLabel", Text = p.label, FontSize = 70.0, Size = 7.0, MinMaxSize = { 1, 100 },
      BlendMode = "Additive", OrientationOption = "Camera View Direction", Color = groups[p.g].color },
    GUI = { Name = p.label .. " label", Path = "/Asteroid Families/Tilted Planes/" .. groups[p.g].name, Focusable = false } })
  table.insert(byGroup[p.g], "'" .. id .. "'"); table.insert(byGroup[p.g], "'" .. id .. "Label'")
end
local function cmd(ids, v)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(v) .. ") end"
end
local actionIds = {}
local function reg(id, name, ids, v)
  openspace.action.registerAction({ Identifier = id, Name = name, Command = cmd(ids, v), GuiPath = "/Asteroid Families/Tilted Planes", IsLocal = true })
  table.insert(actionIds, id)
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for k, g in pairs(groups) do
    reg("tiltplanes." .. k .. ".show", "Show " .. g.name .. " planes", byGroup[k], true)
    reg("tiltplanes." .. k .. ".hide", "Hide " .. g.name .. " planes", byGroup[k], false)
  end
end)
asset.onDeinitialize(function()
  for _, id in ipairs(actionIds) do openspace.action.removeAction(id) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@GL@", gl).replace("@ROWS@", rows)
(out/"tilted-planes.asset").write_text(asset)
