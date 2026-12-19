"""Reference markers along the a_p axis of the combined chart: planets (Earth, Mars, Jupiter) and Jupiter mean-motion resonances."""
import numpy as np, pathlib
HERE = pathlib.Path(__file__).parent; AU = 149597870.7
out = HERE/"output/markers"; out.mkdir(parents=True, exist_ok=True)
AJ = 5.2044
planets = [("Earth", 1.0000), ("Mars", 1.5237), ("Jupiter", AJ)]
res = [("4:1", 4, 1), ("7:2", 7, 2), ("3:1", 3, 1), ("5:2", 5, 2), ("7:3", 7, 3), ("2:1", 2, 1)]
resos = [(f"{n} J ({AJ*(q/p)**(2/3):.3f})", AJ*(q/p)**(2/3)) for n, p, q in [(r[0], r[1], r[2]) for r in res]]
def ticks(items, L, n=160):
    pts = []
    for _, a in items:
        t = np.linspace(0, L, n)
        pts += [(a, y, 0) for y in t] + [(a, 0, z) for z in t]
    return np.array(pts) * AU
np.savetxt(out/"planet_ticks.csv", ticks(planets, 0.45), delimiter=",", header="x,y,z", comments="", fmt="%.1f")
np.savetxt(out/"resonance_ticks.csv", ticks(resos, 0.30), delimiter=",", header="x,y,z", comments="", fmt="%.1f")
def lua(items, L): return ",\n".join(f'  {{ text = "{n}", a = {a:.4f} }}' for n, a in items)
asset = '''-- Reference markers along the a_p axis of the combined chart (parent CombinedFamilyCatalog): L-shaped ticks at the semi-major axes
-- of Earth, Mars and Jupiter (white), and at the Jupiter mean-motion resonances 4:1, 7:2, 3:1, 5:2, 7:3, 2:1 (magenta, shorter).
-- Mars and Jupiter lie outside the plotted range of the families; scroll the axis to see them. Resonance a from a_J = 5.2044 AU.
local planets = {
@PL@
}
local resonances = {
@RES@
}
local nodes = {}
local labelIds = {}
local function add(group, items, file, color, L, size, size3)
  table.insert(nodes, {
    Identifier = "AxisMarkers" .. group,
    Parent = "CombinedFamilyCatalog",
    Renderable = { Type = "RenderablePointCloud", File = asset.resource(file), Unit = "Km", Opacity = 0.9,
      Coloring = { FixedColor = color }, SizeSettings = { ScaleFactor = size3, ScaleExponent = 8.4 } },
    GUI = { Name = "a_p " .. group .. " ticks", Path = "/Asteroid Families/Axis Markers" }
  })
  for i, it in ipairs(items) do
    local id = "AxisMarkers" .. group .. "Label" .. i
    table.insert(labelIds, id)
    table.insert(nodes, {
      Identifier = id,
      Parent = "CombinedFamilyCatalog",
      Transform = { Translation = { Type = "StaticTranslation", Position = { it.a * 149597870.7e3, (L + 0.03) * 149597870.7e3, 0.0 } } },
      Renderable = { Type = "RenderableLabel", Text = it.text, FontSize = 70.0, Size = size, MinMaxSize = { 1, 100 },
        BlendMode = "Additive", OrientationOption = "Camera View Direction", Color = color },
      GUI = { Name = "a_p " .. group .. " label " .. it.text, Path = "/Asteroid Families/Axis Markers", Focusable = false }
    })
  end
end
add("Planets", planets, "planet_ticks.csv", { 1.0, 1.0, 1.0 }, 0.45, 8.0, 2.5)
add("Resonances", resonances, "resonance_ticks.csv", { 1.0, 0.4, 0.9 }, 0.30, 7.6, 1.5)
local ids = {}
for i, n in ipairs(nodes) do ids[i] = "'" .. n.Identifier .. "'" end
local function setAll(v)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(v) .. ") end"
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  openspace.action.registerAction({ Identifier = "axismarkers.show", Name = "Show a_p axis markers", Command = setAll(true), GuiPath = "/Asteroid Families/Axis Markers", IsLocal = true })
  openspace.action.registerAction({ Identifier = "axismarkers.hide", Name = "Hide a_p axis markers", Command = setAll(false), GuiPath = "/Asteroid Families/Axis Markers", IsLocal = true })
end)
asset.onDeinitialize(function()
  openspace.action.removeAction("axismarkers.show"); openspace.action.removeAction("axismarkers.hide")
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@PL@", lua(planets, 0)).replace("@RES@", lua(resos, 0))
(out/"axis-markers.asset").write_text(asset)
