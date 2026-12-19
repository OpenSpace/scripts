"""Wireframe planes of constant a_p at the thin features found by plane_search.py (parent CombinedFamilyCatalog)."""
import numpy as np, pathlib
HERE = pathlib.Path(__file__).parent.parent; AU = 149597870.7
out = HERE/"output/resplanes"; out.mkdir(parents=True, exist_ok=True)
PL = [  # (label, a_p of the dip/spike found by vertical_census.py, key); families = how many families show it
  ("7:2 (2.2551, 4 fam)", 2.2551, "p00"), ("17:5 (2.3019, 4 fam)", 2.3019, "p01"), ("16:5 (2.3979, 7 fam)", 2.3979, "p02"),
  ("19:6? (2.4175, 8 fam)", 2.4175, "p03"), ("14:5 (2.6235, 7 fam)", 2.6235, "p04"), ("11:4 (2.6490, 6 fam)", 2.6490, "p05"),
  ("13:5 (2.7525, 7 fam)", 2.7525, "p06"), ("22:9 (2.8677, 9 fam)", 2.8677, "p07"), ("11:5 (3.0765, 11 fam)", 3.0765, "p08"),
  ("13:6 (3.1059, 9 fam)", 3.1059, "p09"), ("15:7 (3.1293, 11 fam)", 3.1293, "p10"), ("17:8 (3.1467, 8 fam)", 3.1467, "p11"),
  ("21:10 (3.1743, 22 fam)", 3.1743, "p12"), ("31:15 (3.2079, 8 fam)", 3.2079, "p13")]
E, S, STEP, N = 0.45, 0.60, 0.05, 200
def grid(a):
    pts = []
    for e in np.arange(0, E + 1e-9, STEP): pts += [(a, e, s) for s in np.linspace(0, S, N)]
    for s in np.arange(0, S + 1e-9, STEP): pts += [(a, e, s) for e in np.linspace(0, E, N)]
    return np.array(pts) * AU
for _, a, k in PL: np.savetxt(out/f"plane_{k}.csv", grid(a), delimiter=",", header="x,y,z", comments="", fmt="%.1f")
rows = ",\n".join(f'  {{ name = "{n}", a = {a}, file = "plane_{k}.csv" }}' for n, a, k in PL)
asset = '''-- Planes of constant a_p found by plane_search.py (the sharpest thin feature in each of Flora, Vesta, Themis, Euphrosyne/Alauda).
-- Each is a wireframe 0.45 AU in e_p by 0.6 AU in sin i_p. Parent CombinedFamilyCatalog.
local planes = {
@ROWS@
}
local AU = 149597870.7e3
local nodes, ids = {}, {}
for i, p in ipairs(planes) do
  table.insert(nodes, { Identifier = "ResPlane" .. i, Parent = "CombinedFamilyCatalog",
    Renderable = { Type = "RenderablePointCloud", File = asset.resource(p.file), Unit = "Km", Opacity = 0.7,
      Coloring = { FixedColor = { 0.3, 0.9, 1.0 } }, SizeSettings = { ScaleFactor = 0.8, ScaleExponent = 8.4 } },
    GUI = { Name = "Plane " .. p.name, Path = "/Asteroid Families/Resonance Planes" } })
  table.insert(nodes, { Identifier = "ResPlaneLabel" .. i, Parent = "CombinedFamilyCatalog",
    Transform = { Translation = { Type = "StaticTranslation", Position = { p.a * AU, 0.48 * AU, 0.0 } } },
    Renderable = { Type = "RenderableLabel", Text = p.name, FontSize = 70.0, Size = 5.0, MinMaxSize = { 1, 100 },
      BlendMode = "Additive", OrientationOption = "Camera View Direction", Color = { 0.3, 0.9, 1.0 } },
    GUI = { Name = "Plane label " .. p.name, Path = "/Asteroid Families/Resonance Planes", Focusable = false } })
end
for i, n in ipairs(nodes) do ids[i] = "'" .. n.Identifier .. "'" end
local function setAll(v)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(v) .. ") end"
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  openspace.action.registerAction({ Identifier = "resplanes.show", Name = "Show resonance planes", Command = setAll(true), GuiPath = "/Asteroid Families/Resonance Planes", IsLocal = true })
  openspace.action.registerAction({ Identifier = "resplanes.hide", Name = "Hide resonance planes", Command = setAll(false), GuiPath = "/Asteroid Families/Resonance Planes", IsLocal = true })
end)
asset.onDeinitialize(function()
  openspace.action.removeAction("resplanes.show"); openspace.action.removeAction("resplanes.hide")
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@ROWS@", rows)
(out/"resonance-planes.asset").write_text(asset)
