"""Wireframe ejection-speed shells (spheres in the Gauss velocity metric = ellipsoids in the a_p/e_p/sin i_p plot)."""
import numpy as np, pathlib
from sphere_fit import load
HERE = pathlib.Path(__file__).parent.parent
AU = 149597870.7
FAM = [("Vesta","1001_vesta.csv",(0.9,0.3,0.3)),("Flora","1002_flora.csv",(0.3,0.8,0.4)),
       ("Erigone","1006_erigone.csv",(0.4,0.6,1.0)),("Phocaea","4001_phocaea.csv",(1.0,0.8,0.3))]
RAD = [100, 200, 300, 500]  # m/s
rows = []
for nm, f, col in FAM:
    P = load(f); c = np.median(P, 0); a0 = c[0]; vo = 29780/np.sqrt(a0)
    for v in RAD:
        r = v/vo
        rows.append(f'  {{ fam = "{nm}", v = {v}, color = {{ {col[0]}, {col[1]}, {col[2]} }}, '
                    f'pos = {{ {c[0]*AU:.1f}, {c[1]*AU:.1f}, {c[2]*AU:.1f} }}, '
                    f'axes = {{ {r/np.sqrt(1.25)*a0*AU:.1f}, {r/np.sqrt(2)*AU:.1f}, {r/np.sqrt(2)*AU:.1f} }} }}')
    print(nm, "centre a_p %.4f e_p %.4f sin_i %.4f"%tuple(c))
asset = '''-- Ejection-speed shells for the Nesvorny family plot (Gauss metric: dv^2 = vo^2 [5/4 (da/a)^2 + 2 de^2 + 2 dsin(i)^2]).
-- A sphere of constant speed is an ellipsoid in the plot. Each shell is centred on the family's median proper elements.
-- Parent: CombinedFamilyCatalog (load the combined chart asset first). Radii 100, 200, 300 and 500 m/s.
local shells = {
@ROWS@
}
local nodes = {}
for i, s in ipairs(shells) do
  nodes[i] = {
    Identifier = "VelocityShell" .. s.fam .. s.v,
    Parent = "CombinedFamilyCatalog",
    Transform = {
      Translation = { Type = "StaticTranslation", Position = s.pos },
      Scale = { Type = "StaticScale", Scale = s.axes }
    },
    Renderable = {
      Type = "RenderableSphericalGrid",
      Color = s.color,
      LineWidth = 1.0,
      LatSegments = 16,
      LongSegments = 32,
      Opacity = 0.6
    },
    GUI = { Name = s.fam .. " " .. s.v .. " m/s shell", Path = "/Asteroid Families/Velocity Shells/" .. s.fam,
            Description = "Constant ejection speed of " .. s.v .. " m/s from the median of the " .. s.fam .. " family (Gauss metric)." }
  }
end
local function setAll(value)
  return "for _, id in ipairs({" .. table.concat((function() local t = {} for i, n in ipairs(nodes) do t[i] = "'" .. n.Identifier .. "'" end return t end)(), ",") ..
    "}) do openspace.setPropertyValueSingle('Scene.' .. id .. '.Renderable.Enabled', " .. tostring(value) .. ") end"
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
'''.replace("@ROWS@", ",\n".join(rows))
out = HERE/"output/shells"; out.mkdir(parents=True, exist_ok=True)
def wire(ctr, ax, nlat=11, nlon=24, n=240):
    t = np.linspace(0, 2*np.pi, n); pts = []
    for la in np.linspace(-np.pi/2, np.pi/2, nlat+2)[1:-1]:
        pts += [(np.cos(la)*np.cos(u), np.cos(la)*np.sin(u), np.sin(la)) for u in t]
    for lo in np.linspace(0, np.pi, nlon//2, endpoint=False):
        pts += [(np.cos(u)*np.cos(lo), np.cos(u)*np.sin(lo), np.sin(u)) for u in t]
    return np.array(pts)*ax + ctr
for i, r in enumerate(rows): pass
(out/"velocity-shells.asset").write_text(asset)
