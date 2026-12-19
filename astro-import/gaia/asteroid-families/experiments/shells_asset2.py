import numpy as np, pathlib, re
import shells_asset as sa
from sphere_fit import load
HERE = sa.HERE; out = HERE/"output/shells"
lines = []
for nm, f, col in sa.FAM:
    P = load(f); c = np.median(P, 0); a0 = c[0]; vo = 29780/np.sqrt(a0)
    for v in sa.RAD:
        r = v/vo; ax = np.array([r/np.sqrt(1.25)*a0, r/np.sqrt(2), r/np.sqrt(2)])*sa.AU
        W = sa.wire(c*sa.AU, ax)
        np.savetxt(out/f"shell_{nm}_{v}.csv", W, delimiter=",", header="x,y,z", comments="", fmt="%.1f")
        lines.append(f'  {{ fam = "{nm}", v = {v}, color = {{ {col[0]}, {col[1]}, {col[2]} }} }}')
asset = '''-- Ejection-speed shells for the Nesvorny family plot. Gauss metric dv^2 = vo^2 [5/4 (da/a)^2 + 2 de^2 + 2 dsin(i)^2], so a
-- sphere of constant speed is an ellipsoid in the (a_p, e_p, sin i_p) plot. Each shell is centred on the family's median proper
-- elements; radii 100, 200, 300 and 500 m/s. Parent CombinedFamilyCatalog (load the combined chart asset first).
local shells = {
@ROWS@
}
local nodes = {}
local ids = {}
for i, s in ipairs(shells) do
  nodes[i] = {
    Identifier = "VelocityShell" .. s.fam .. s.v,
    Parent = "CombinedFamilyCatalog",
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource("shell_" .. s.fam .. "_" .. s.v .. ".csv"),
      Unit = "Km",
      Opacity = 0.7,
      Coloring = { FixedColor = s.color },
      SizeSettings = { ScaleFactor = 0.5, ScaleExponent = 8.4 }
    },
    GUI = { Name = s.fam .. " " .. s.v .. " m/s shell", Path = "/Asteroid Families/Velocity Shells/" .. s.fam,
            Description = "Constant ejection speed of " .. s.v .. " m/s from the median of the " .. s.fam .. " family (Gauss metric)." }
  }
  ids[i] = "'" .. nodes[i].Identifier .. "'"
end
local function setAll(value)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(value) .. ") end"
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  openspace.action.registerAction({ Identifier = "shells.show", Name = "Show velocity shells", Command = setAll(true), GuiPath = "/Asteroid Families/Velocity Shells", IsLocal = true })
  openspace.action.registerAction({ Identifier = "shells.hide", Name = "Hide velocity shells", Command = setAll(false), GuiPath = "/Asteroid Families/Velocity Shells", IsLocal = true })
end)
asset.onDeinitialize(function()
  openspace.action.removeAction("shells.show"); openspace.action.removeAction("shells.hide")
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@ROWS@", ",\n".join(lines))
(out/"velocity-shells.asset").write_text(asset)
