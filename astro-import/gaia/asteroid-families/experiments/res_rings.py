"""Solar-system-view counterpart of the resonance planes: a circle of radius a_p around the Sun (ecliptic plane) for each plane."""
import json, math, pathlib
HERE = pathlib.Path(__file__).parent.parent
W = {w['name']: w['a_fit'] for w in json.load(open(HERE/'data/proper/resonance_widths.json'))}
AU = 149597870700.0
RES = [("7:2", 2.2551), ("17:5", 2.3019), ("16:5", 2.3979), ("19:6?", 2.4175), ("14:5", 2.6235), ("11:4", 2.6490), ("13:5", 2.7525),
       ("22:9", 2.8677), ("11:5", 3.0765), ("13:6", 3.1059), ("15:7", 3.1293), ("17:8", 3.1467), ("21:10", 3.1743), ("31:15", 3.2079)]
rows = []
for i, (n, a) in enumerate([(n, W.get(n, a)) for n, a in RES]):
    th = math.radians(20 + i * 23)            # stagger the labels around the ring so they do not overlap
    rows.append(f'  {{ name = "{n} ({a:.4f} AU)", a = {a}, pos = {{ {a*AU*math.cos(th):.6e}, {a*AU*math.sin(th):.6e}, 0.0 }} }}')
asset = '''-- Resonance rings: for each constant-a_p resonance plane of the family chart, a circle of the same semi-major axis around the Sun in the
-- ecliptic plane (the solar-system view of the same gap). a_p values are the dips/spikes found across families (vertical_census.py),
-- near the labelled Jupiter mean-motion resonance. Rings are RenderableRadialGrid circles; labels sit at staggered angles.
local transforms = asset.require("scene/solarsystem/sun/transforms")
local AU = 149597870700.0
local rings = {
@ROWS@
}
local Color = { 0.3, 0.9, 1.0 }
local nodes, ids = {}, {}
for i, r in ipairs(rings) do
  table.insert(nodes, {
    Identifier = "ResonanceRing" .. i,
    Parent = transforms.SunEclipJ2000.Identifier,
    Renderable = {
      Type = "RenderableRadialGrid",
      Radii = { 0.0, r.a * AU },
      GridSegments = { 1, 1 },
      Color = Color,
      LineWidth = 1.5,
      Opacity = 0.7
    },
    GUI = { Name = "Resonance ring " .. r.name, Path = "/Asteroid Families/Resonance Rings",
            Description = "Circle at a = " .. r.a .. " AU: the solar-system view of a constant-a_p gap/ridge in the proper-element chart." }
  })
  table.insert(nodes, {
    Identifier = "ResonanceRingLabel" .. i,
    Parent = transforms.SunEclipJ2000.Identifier,
    Transform = { Translation = { Type = "StaticTranslation", Position = r.pos } },
    Renderable = { Type = "RenderableLabel", Text = r.name, FontSize = 70.0, Size = 8.0, MinMaxSize = { 1, 100 },
      BlendMode = "Additive", OrientationOption = "Camera View Direction", Color = Color },
    GUI = { Name = "Resonance ring label " .. r.name, Path = "/Asteroid Families/Resonance Rings", Focusable = false }
  })
end
for _, n in ipairs(nodes) do table.insert(ids, string.format("%q", n.Identifier)) end

local function command(mode)
  local value = mode == "show" and "true" or mode == "hide" and "false" or "state"
  local head = mode == "toggle" and "local state = not openspace.propertyValue('Scene.ResonanceRing1.Renderable.Enabled') " or ""
  return head .. "for _, id in ipairs({ " .. table.concat(ids, ", ") .. " }) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. value .. ") end"
end
local actions = {}
for _, mode in ipairs({ "show", "hide", "toggle" }) do
  table.insert(actions, { Identifier = "resrings." .. mode,
    Name = (mode == "show" and "Show " or mode == "hide" and "Hide " or "Toggle ") .. "resonance rings",
    Command = command(mode), GuiPath = "/Asteroid Families/Resonance Rings", IsLocal = true })
end

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do openspace.action.registerAction(a) end
end)
asset.onDeinitialize(function()
  for i = #actions, 1, -1 do openspace.action.removeAction(actions[i].Identifier) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@ROWS@", ",\n".join(rows))
out = HERE/"output/resrings"; out.mkdir(parents=True, exist_ok=True)
(out/"resonance-rings.asset").write_text(asset)
print("wrote", out/"resonance-rings.asset")
