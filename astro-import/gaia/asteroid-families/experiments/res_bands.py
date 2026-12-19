"""Resonance bands: translucent RenderableDisc annuli (like the habitable zone) centred on each resonance a_p, width exaggerated to be visible."""
import json, pathlib
HERE = pathlib.Path(__file__).parent.parent
W = {w['name']: w for w in json.load(open(HERE/'data/proper/resonance_widths.json'))}
RES = [("7:2", 2.2551), ("17:5", 2.3019), ("16:5", 2.3979), ("19:6?", 2.4175), ("14:5", 2.6235), ("11:4", 2.6490), ("13:5", 2.7525),
       ("22:9", 2.8677), ("11:5", 3.0765), ("13:6", 3.1059), ("15:7", 3.1293), ("17:8", 3.1467), ("21:10", 3.1743), ("31:15", 3.2079)]
rows = ",\n".join(f'  {{ name = "{n} ({W[n]["a_fit"]:.4f} AU, FWHM {W[n]["fwhm"]*1000:.2f} mAU)", a = {W[n]["a_fit"]:.5f}, fwhm = {max(W[n]["fwhm"], 0.0004):.5f} }}'
                  for n, a in RES if n in W)
asset = '''-- Resonance bands: for each constant-a_p resonance plane of the family chart, a translucent band (RenderableDisc, like the habitable zone)
-- around the Sun in the ecliptic plane. Centre and width are measured from the data (measure_widths.py: stacked family density profiles,
-- Gaussian fit; fwhm is the full width at half maximum in AU, floored at 0.0004 AU). The displayed width is the measured FWHM times
-- Exaggeration, because the real gaps are thinner than a pixel. Actions resbands.wider / resbands.narrower scale it by 1.5.
local transforms = asset.require("scene/solarsystem/sun/transforms")
local AU = 149597870700.0
local Exaggeration = 15      -- displayed width = measured FWHM x this (the real gaps are thinner than a pixel); capped below
local MaxHalfWidth = 0.03   -- AU
local bands = {
@ROWS@
}
local texture = openspace.createSingleColorImage("asteroid_family_resonance_band_color", { 0.3, 0.9, 1.0 })
local nodes, ids = {}, {}
for i, b in ipairs(bands) do
  local hw = math.min(b.fwhm * Exaggeration / 2, MaxHalfWidth)
  local outer = (b.a + hw) * AU
  table.insert(nodes, {
    Identifier = "ResonanceBand" .. i,
    Parent = transforms.SunEclipJ2000.Identifier,
    Renderable = { Type = "RenderableDisc", Size = outer, Width = 2 * hw * AU / outer, Texture = texture, Opacity = 0.35 },
    GUI = { Name = "Resonance band " .. b.name, Path = "/Asteroid Families/Resonance Bands",
            Description = "Measured width " .. b.fwhm .. " AU (FWHM) around a = " .. b.a .. " AU, shown " .. Exaggeration .. "x wider." }
  })
  table.insert(ids, string.format("%q", "ResonanceBand" .. i))
end
local function command(mode)
  local value = mode == "show" and "true" or mode == "hide" and "false" or "state"
  local head = mode == "toggle" and "local state = not openspace.propertyValue('Scene.ResonanceBand1.Renderable.Enabled') " or ""
  return head .. "for _, id in ipairs({ " .. table.concat(ids, ", ") .. " }) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. value .. ") end"
end
local actions = {}
for _, mode in ipairs({ "show", "hide", "toggle" }) do
  table.insert(actions, { Identifier = "resbands." .. mode,
    Name = (mode == "show" and "Show " or mode == "hide" and "Hide " or "Toggle ") .. "resonance bands",
    Command = command(mode), GuiPath = "/Asteroid Families/Resonance Bands", IsLocal = true })
end
for _, w in ipairs({ { "wider", "Make resonance bands wider", 1.5 }, { "narrower", "Make resonance bands narrower", 1 / 1.5 } }) do
  table.insert(actions, { Identifier = "resbands." .. w[1], Name = w[2], GuiPath = "/Asteroid Families/Resonance Bands", IsLocal = true,
    Command = "for _, id in ipairs({ " .. table.concat(ids, ", ") .. " }) do local s = 'Scene.' .. id .. '.Renderable.' " ..
      "local outer = openspace.propertyValue(s .. 'Size') local inner = outer * (1 - openspace.propertyValue(s .. 'Width')) " ..
      "local c = (outer + inner) / 2 local hw = (outer - inner) / 2 * " .. w[3] .. " " ..
      "openspace.setPropertyValueSingle(s .. 'Size', c + hw) openspace.setPropertyValueSingle(s .. 'Width', 2 * hw / (c + hw)) end" })
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do openspace.action.registerAction(a) end
end)
asset.onDeinitialize(function()
  for i = #actions, 1, -1 do openspace.action.removeAction(actions[i].Identifier) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@ROWS@", rows)
out = HERE/"output/resbands"; out.mkdir(parents=True, exist_ok=True); (out/"resonance-bands.asset").write_text(asset)
