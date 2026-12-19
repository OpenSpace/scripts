"""Spheres tangent to the Vesta wall (plane a_p = A0 through the wall centroid) with radii R, centre on the +a_p (body) side,
drawn as wireframes in chart coordinates (isotropic AU). Usage: wall_spheres.py [A0 e0 sini0]"""
import sys, numpy as np, pathlib
import shells_asset as sa
HERE = sa.HERE; out = HERE/"output/wallspheres"; out.mkdir(parents=True, exist_ok=True)
A0, E0, S0 = (float(x) for x in sys.argv[1:4]) if len(sys.argv) > 3 else (2.257, 0.100, 0.120)
fit = np.load(HERE/"data/proper/wall_fit_R.npy")  # R, cx, cy, cz, rms: least-squares sphere of fixed R through the Vesta clump sheet
fit = [f for f in fit if round(f[0], 2) in (0.12, 0.2, 0.3, 0.5)]
rows = []
for R, cx, cy, cz, rms in fit:
    W = sa.wire(np.array([cx, cy, cz]) * sa.AU, np.array([R, R, R]) * sa.AU, nlat=17, nlon=36, n=360)
    np.savetxt(out/f"wallsphere_{int(round(R*1000)):03d}.csv", W, delimiter=",", header="x,y,z", comments="", fmt="%.1f")
    rows.append(f'  {{ r = {int(round(R*1000))} }}')
asset = '''-- Wireframe spheres least-squares fitted (fixed radius, free centre) to the Vesta clump sheet, radii 0.12, 0.2, 0.3, 0.5 AU
-- (chart units are isotropic). Shows where else the plot crosses a sphere of that curvature. Parent: CombinedFamilyCatalog.
local spheres = {
@ROWS@
}
local nodes, ids = {}, {}
for i, s in ipairs(spheres) do
  nodes[i] = {
    Identifier = "WallSphere" .. s.r,
    Parent = "CombinedFamilyCatalog",
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource("wallsphere_" .. string.format("%03d", s.r) .. ".csv"),
      Unit = "Km", Opacity = 0.8,
      Coloring = { FixedColor = { 1.0, 1.0, 1.0 } },
      SizeSettings = { ScaleFactor = 0.5, ScaleExponent = 8.4 }
    },
    GUI = { Name = "Vesta wall sphere R=" .. s.r / 1000 .. " AU", Path = "/Asteroid Families/Wall Spheres" }
  }
  ids[i] = "'" .. nodes[i].Identifier .. "'"
end
local function setAll(v)
  return "for _, id in ipairs({" .. table.concat(ids, ",") .. "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(v) .. ") end"
end
asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  openspace.action.registerAction({ Identifier = "wallspheres.show", Name = "Show wall spheres", Command = setAll(true), GuiPath = "/Asteroid Families/Wall Spheres", IsLocal = true })
  openspace.action.registerAction({ Identifier = "wallspheres.hide", Name = "Hide wall spheres", Command = setAll(false), GuiPath = "/Asteroid Families/Wall Spheres", IsLocal = true })
end)
asset.onDeinitialize(function()
  openspace.action.removeAction("wallspheres.show"); openspace.action.removeAction("wallspheres.hide")
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
'''.replace("@ROWS@", ",\n".join(rows)).replace("@A0@", str(A0)).replace("@E0@", str(E0)).replace("@S0@", str(S0))
(out/"wall-spheres.asset").write_text(asset)
