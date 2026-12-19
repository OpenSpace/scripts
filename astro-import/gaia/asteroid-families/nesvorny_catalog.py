"""Build an OpenSpace asset of the whole Nesvorny (2026) asteroid-family catalog (335 families, ApJS 283, 63).

Reads data/nesvorny/ (run fetch_nesvorny.py first) and writes output/catalog/: one point-cloud CSV per family and
asteroid-family-catalog.asset. Like the Gaia plot this is proper-element space, not real positions:
x = a_p, y = e_p * scale, z = sin(i_p) * scale, in AU, written in km (RenderablePointCloud has no AU unit).
(The membership files' third column is sin(i_p), although the catalog Readme says degrees: Vesta is 0.111.)
With --combined the asset also draws the Gaia DR4 groups made by asteroid_families.py --exclude-catalog (same output folder).
Families are colored by taxonomic complex (lowercase c/x/s are provisional types the catalog assigns from albedo)
and grouped in the GUI by belt region from the FIN number: 1XXX inner, 2XXX middle, 3XXX outer, 4XXX-6XXX the
same regions at high inclination (sin i_p > 0.3).
"""
import argparse
import csv
import pathlib
import re

import numpy as np

HERE = pathlib.Path(__file__).parent
AU_KM = 149597870.7
REGIONS = {1: "Inner belt", 2: "Middle belt", 3: "Outer belt", 4: "High inclination, inner belt",
           5: "High inclination, middle belt", 6: "High inclination, outer belt"}
# taxonomic complex (first letter of the catalog's type, upper-cased) -> color
COLORS = {"S": (0.95, 0.55, 0.15), "Q": (0.95, 0.55, 0.15), "A": (0.95, 0.55, 0.15),
          "C": (0.25, 0.65, 1.00), "B": (0.25, 0.65, 1.00), "F": (0.25, 0.65, 1.00), "G": (0.25, 0.65, 1.00),
          "X": (0.95, 0.88, 0.30), "E": (0.95, 0.88, 0.30), "M": (0.95, 0.88, 0.30), "P": (0.95, 0.88, 0.30),
          "D": (0.90, 0.25, 0.25), "T": (0.90, 0.25, 0.25),
          "V": (0.35, 0.90, 0.40),
          "L": (0.95, 0.25, 0.75), "K": (0.95, 0.25, 0.75)}
UNKNOWN = (0.55, 0.55, 0.60)


def read_list(root):
    fams = {}
    for line in (root / "list_of_families.txt").read_text(errors="replace").splitlines():
        p = line.split(None, 13)
        # FINs whose number and name are both "-1"/"-" are placeholders for families removed from the catalog
        if len(p) >= 13 and re.fullmatch(r"[1-6]\d\d\d", p[0]) and p[2] != "-":
            fams[int(p[0])] = {"num": p[1], "name": p[2], "n": int(p[4]), "tax": p[5], "albedo": float(p[6]),
                               "age": float(p[10]), "comment": p[13].strip() if len(p) > 13 else ""}
    return fams


def read_members(path):
    rows = []
    for line in path.read_text(errors="replace").splitlines():
        p = line.split()
        if len(p) >= 9:
            rows.append((float(p[0]), float(p[1]), float(p[2]), float(p[5]), int(p[6]),
                         int(p[-1]) if p[-1].isdigit() else 0))
    return np.array(rows)


def lua_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', "'") + '"'


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default=HERE / "data" / "nesvorny")
    p.add_argument("--output", default=HERE / "output" / "catalog")
    p.add_argument("--scale", type=float, default=1.0, help="multiplier for e_p and sin(i_p) axes (AU per unit)")
    p.add_argument("--label-min", type=int, default=3000, help="label families with at least this many members")
    p.add_argument("--combined", action="store_true",
                   help="also draw the Gaia groups (needs groups.json and the Gaia CSVs in --output; see docstring)")
    a = p.parse_args()
    root, out = pathlib.Path(a.input), pathlib.Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    fams = read_list(root)
    by_key = {(f["num"], f["name"]): fin for fin, f in fams.items()}
    by_name = {f["name"]: fin for fin, f in fams.items() if f["num"] == "-1"}  # families named only by a designation
    skip = {("2344", "Xizang")}  # FIN 2036 is listed as removed ("2344 Xizang removed") but its membership file is still there

    entries, used = [], set()
    for path in sorted((root / "Membership").glob("*.fam3")):
        prefix, num, name = re.match(r"([a-z0-9]+)_(\d+)_(.+)\.fam3", path.name).groups()
        if (num, name) in skip:
            print("skipping", path.name, "(family removed in list_of_families.txt)")
            continue
        fin = by_key.get((num, name)) or by_name.get(name)
        if fin in used:
            fin = None
        info = fams.get(fin)
        if info is None:
            print("no list entry for", path.name)
            info = {"num": num, "name": name, "tax": "-", "albedo": -1.0, "age": -1.0, "comment": ""}
        used.add(fin)
        m = read_members(path)
        if not len(m):
            continue
        slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()
        ident = str(fin) if fin else f"x{prefix}{num}"
        file = f"{ident}_{slug}.csv"
        cols = ["x", "y", "z", "a_p", "e_p", "sin_ip", "H", "n_opp", "number"]
        with open(out / file, "w", newline="") as fh:
            fh.write(f"# Nesvorny 2026 family {ident} ({info['name']}); x=a_p, y=e_p*{a.scale}, z=sin(i_p)*{a.scale}, "
                     f"in km (1 AU = {AU_KM} km)\n")
            w = csv.writer(fh)
            w.writerow(cols)
            w.writerows(np.column_stack([m[:, 0] * AU_KM, m[:, 1] * a.scale * AU_KM, m[:, 2] * a.scale * AU_KM,
                                         m[:, 0], m[:, 1], m[:, 2], m[:, 3], m[:, 4], m[:, 5]]).tolist())
        region = REGIONS.get(fin // 1000, "Other") if fin else "Other"
        tax = info["tax"]
        letter = tax[0].upper() if tax[0].isalpha() else "-"
        entries.append({"id": ident, "file": file, "name": f"{name} ({num})" if num != "0" else name,
                        "fin": fin or 0, "tax": tax, "n": len(m), "region": region, "age": info["age"],
                        "color": COLORS.get(letter, UNKNOWN),
                        "center": [round(float(np.median(m[:, i])), 3) for i in range(3)],
                        "label": len(m) >= a.label_min})
    entries.sort(key=lambda e: (e["fin"] == 0, e["fin"], e["name"]))
    print(len(entries), "families,", sum(e["n"] for e in entries), "members,", sum(e["label"] for e in entries), "labels")

    rows = []
    for e in entries:
        rows.append("  { id = %s, file = %s, name = %s, tax = %s, n = %d, region = %s, color = { %.2f, %.2f, %.2f }, "
                    "center = { %s, %s, %s }%s }" % (
                        lua_str(e["id"]), lua_str(e["file"]), lua_str(e["name"]), lua_str(e["tax"]), e["n"],
                        lua_str(e["region"]), *e["color"], *e["center"], ", label = true" if e["label"] else ""))
    scale_txt = "1 AU per unit" if a.scale == 1 else f"1 AU per unit for a_p and {a.scale:g} AU per unit for e_p and sin i_p"
    if a.combined:
        import json
        import families_common as fc
        stats = json.loads((out / "groups.json").read_text())
        grows = []
        for name, (gid, gname, gcolor) in fc.GAIA_INFO.items():
            st = stats[name]
            ctr = ", center = { %s, %s, %s }" % tuple(st["center"]) if name != "background" else ""
            grows.append('  { id = "%s", file = "%s.csv", name = "%s", color = { %.2f, %.2f, %.2f }, n = %d%s }' % (
                gid, name, gname, *gcolor, st["count"], ctr))
        v = dict(P="Combined", GUIROOT=lua_str("/Solar System/Small Bodies/Asteroid Families/Gaia + Nesvorny 2026 Combined"),
                 CATROOT='GuiRoot .. "/Nesvorny 2026"', PARENT_X="0.0", PARENT_Y="0.0", PARENT_Z="2.0054", FOCUS_X="2.8", FOCUS_Y="0.2", FOCUS_Z="0.3837", OPACITY="0.7", CHART='"CombinedFamily", "CombinedGaia"', ACTIONID="combined",
                 CHARTNAME="Gaia + Nesvorny 2026 combined", CHARTPATH="Gaia + Nesvorny 2026 Combined",
                 TITLE="Asteroid Families, Gaia + Nesvorny 2026: Proper Elements",
                 HEAD="Gaia DR4 asteroid families plus the Nesvorny (2026) catalog",
                 DESC="Two data sets in one proper-element plot. The Gaia DR4 layer (Gaia's four families, plus the Gaia objects in no family of either data set, in gray) is drawn at full strength, and the Nesvorny (2026) layer is the whole catalog of @NFAM@ families. The two layers are separate catalogs with their own computed proper elements and their own membership, so an asteroid can appear in both, at slightly different positions, and the same family (Eos, Koronis, Massalia) can differ in size. Toggle the layers under the Gaia and Nesvorny 2026 folders in the GUI.",
                 GAIA_CODE=GAIA.replace("@GAIA_ROWS@", ",\n".join(grows)),
                 META_NAME="Asteroid Families, Gaia DR4 + Nesvorny 2026: Proper Elements",
                 META_DESC="Gaia DR4 asteroid families and the Nesvorny (2026) catalog of @NFAM@ families in one proper-element plot (a_p, e_p, sin i_p).")
    else:
        v = dict(P="Nesvorny", GUIROOT=lua_str("/Solar System/Small Bodies/Asteroid Families/Nesvorny 2026 Catalog"),
                 CATROOT="GuiRoot", PARENT_X="-2.8", PARENT_Y="6.0", PARENT_Z="0.0", FOCUS_X="2.8", FOCUS_Y="0.2 * Scale", FOCUS_Z="0.25 * Scale", OPACITY="0.9", CHART='"NesvornyFamily"', ACTIONID="nesvorny",
                 CHARTNAME="Nesvorny 2026 catalog", CHARTPATH="Nesvorny 2026 Catalog",
                 TITLE="Asteroid Family Catalog: Proper Elements", HEAD="Nesvorny (2026) asteroid family catalog",
                 DESC="The Nesvorny (2026) catalog of @NFAM@ asteroid families (@NMEM@ members) plotted by proper elements.",
                 GAIA_CODE="", META_NAME="Asteroid Family Catalog (Nesvorny 2026): Proper Elements",
                 META_DESC="The Nesvorny (2026) catalog of @NFAM@ asteroid families plotted in proper-element space (a_p, e_p, sin i_p).")
    tmpl = ASSET
    for k, val in v.items():
        tmpl = tmpl.replace("@" + k + "@", val)
    asset = tmpl.replace("@FAMILIES@", ",\n".join(rows)).replace("@SCALE_TXT@", scale_txt).replace(
        "@NFAM@", str(len(entries))).replace("@NMEM@", f"{sum(e['n'] for e in entries):,}").replace(
        "@SCALE@", repr(a.scale))
    (out / ("gaia-nesvorny-combined.asset" if a.combined else "asteroid-family-catalog.asset")).write_text(
        asset, encoding="utf-8")


GAIA = r'''
-- Gaia DR4 layer: Gaia's four families and the Gaia objects in no family of either data set (e_p > 1 solutions are
-- left out as not physically meaningful, per the Gaia DR4 paper). Same sizes as the Gaia-only asset.
local gaiaGroups = {
@GAIA_ROWS@
}
for _, g in ipairs(gaiaGroups) do
  local background = g.id == "Background"
  table.insert(nodes, {
    Identifier = "CombinedGaia" .. g.id,
    Parent = Parent.Identifier,
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource(g.file),
      Unit = "Km",
      Texture = { Enabled = false },
      Opacity = background and 0.25 or 1.0,
      Coloring = { FixedColor = g.color },
      SizeSettings = {
        ScaleFactor = background and 0.6 or 1.0,
        ScaleExponent = 8.4,
        EnableMaxSizeControl = true,
        MaxSize = 0.3
      }
    },
    GUI = {
      Name = "Gaia: " .. g.name,
      Path = GuiRoot .. "/Gaia",
      Description = g.name .. ": " .. g.n .. " objects from Gaia DR4 (proper elements and family membership from the Gaia DR4 asteroid families data)."
    }
  })
  if g.center then
    table.insert(nodes, {
      Identifier = "CombinedGaiaLabel" .. g.id,
      Parent = Parent.Identifier,
      Transform = {
        Translation = {
          Type = "StaticTranslation",
          Position = { g.center[1] * AU, (g.center[2] * Scale + 0.1) * AU, g.center[3] * Scale * AU }
        }
      },
      Renderable = {
        Type = "RenderableLabel",
        Text = "Gaia: " .. g.name,
        Color = g.color,
        FontSize = 70.0,
        Size = 7.4,
        MinMaxSize = { 1, 100 },
        BlendMode = "Additive",
        OrientationOption = "Camera View Direction"
      },
      GUI = { Name = "Gaia: " .. g.name .. " Label", Path = GuiRoot .. "/Gaia/Labels", Focusable = false }
    })
  end
end
'''


ASSET = r'''-- @HEAD@: @NFAM@ catalog families, @NMEM@ members, in proper-element space (RenderablePointCloud)
-- Not a view of space: each asteroid is plotted by its proper elements. x = proper semi-major axis a_p,
-- y = proper eccentricity e_p, z = proper sin(inclination) sin_ip (@SCALE_TXT@).
-- Generated by nesvorny_catalog.py from https://www2.boulder.swri.edu/~davidn/Proper25 (Nesvorny 2026, ApJS 283, 63,
-- doi:10.3847/1538-4365/ae4bd4). The paper is CC BY 4.0 (attribute the author, title, journal citation and DOI); the
-- download page states no separate data license.
local transforms = asset.require("scene/solarsystem/sun/transforms")

local AU = 149597870700.0
local Scale = @SCALE@

local families = {
@FAMILIES@
}

local GuiRoot = @GUIROOT@
local CatalogRoot = @CATROOT@

-- Parent: places the plot beside the Sun, away from the Gaia plot (a_p = 0 is at the parent's origin).
local Parent = {
  Identifier = "@P@FamilyCatalog",
  Parent = transforms.SunEclipJ2000.Identifier,
  Transform = {
    Translation = { Type = "StaticTranslation", Position = { @PARENT_X@ * AU, @PARENT_Y@ * AU, @PARENT_Z@ * AU } }
  },
  GUI = {
    Name = "@TITLE@",
    Path = GuiRoot,
    Focusable = false,
    Description = [[@DESC@ x is proper semi-major axis (AU), y is proper eccentricity and z is proper sin(inclination), @SCALE_TXT@. This is an abstract plot, not positions in the solar system. Each family is a clump because families are defined by similar proper elements. Colors show the family's taxonomic complex: orange S/Q/A, blue C/B/F/G, yellow X/E/M/P, red D/T, green V, magenta L/K, gray unknown. Lowercase types in the catalog (c, x, s) are provisional and were assigned from albedo.]]
  }
}

-- Fly-to target: empty node at the middle of the data with a bounding sphere about the size of the plot.
local FocusNode = {
  Identifier = "@P@FamilyCatalogFocus",
  Parent = Parent.Identifier,
  Transform = {
    Translation = { Type = "StaticTranslation", Position = { @FOCUS_X@ * AU, @FOCUS_Y@ * AU, @FOCUS_Z@ * AU } }
  },
  BoundingSphere = 1.5 * AU,
  GUI = {
    Name = "Asteroid Family Catalog (focus)",
    Path = GuiRoot,
    Focusable = true,
    Description = "Focus target for the Nesvorny (2026) family catalog plot. Fly here to see the whole plot."
  }
}

local nodes = { Parent, FocusNode }

-- Axes start at a_p = 1.8 AU (the catalog spans 1.84 to 3.68 AU) with e_p = 0 and sin_ip = 0 and are 1.9 AU long.
local AxesOriginA = 1.8
local AxesLength = 1.9
table.insert(nodes, {
  Identifier = "@P@FamilyCatalogAxes",
  Parent = Parent.Identifier,
  Transform = {
    Translation = { Type = "StaticTranslation", Position = { AxesOriginA * AU, 0.0, 0.0 } },
    Scale = { Type = "StaticScale", Scale = AxesLength * AU }
  },
  Renderable = {
    Type = "RenderableCartesianAxes",
    XColor = { 1.0, 0.35, 0.35 },
    YColor = { 0.4, 1.0, 0.4 },
    ZColor = { 0.45, 0.6, 1.0 }
  },
  GUI = {
    Name = "Catalog Axes",
    Path = GuiRoot,
    Focusable = false,
    Description = "Axes of the family-catalog plot. X (red) is proper semi-major axis a_p from 1.8 to 3.7 AU, Y (green) is proper eccentricity e_p and Z (blue) is proper sin(inclination), starting at 0, drawn at the same scale as the plot."
  }
})

local axisLabels = {
  { id = "X", text = "a_p: proper semi-major axis (AU)", pos = { (AxesOriginA + AxesLength) * AU, 0.0, 0.0 } },
  { id = "Y", text = "e_p: proper eccentricity",         pos = { AxesOriginA * AU, AxesLength * AU, 0.0 } },
  { id = "Z", text = "sin i_p: proper inclination",      pos = { AxesOriginA * AU, 0.0, AxesLength * AU } }
}
for _, l in ipairs(axisLabels) do
  table.insert(nodes, {
    Identifier = "@P@FamilyCatalogLabel" .. l.id,
    Parent = Parent.Identifier,
    Transform = { Translation = { Type = "StaticTranslation", Position = l.pos } },
    Renderable = {
      Type = "RenderableLabel",
      Text = l.text,
      FontSize = 70.0,
      Size = 7.8,
      MinMaxSize = { 1, 100 },
      BlendMode = "Additive",
      OrientationOption = "Camera View Direction"
    },
    GUI = { Name = "Axis Label " .. l.id, Path = GuiRoot, Focusable = false }
  })
end

for _, f in ipairs(families) do
  table.insert(nodes, {
    Identifier = "@P@Family" .. f.id,
    Parent = Parent.Identifier,
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource(f.file),
      Unit = "Km",
      Texture = { Enabled = false },
      Opacity = @OPACITY@,
      Coloring = { FixedColor = f.color },
      SizeSettings = {
        ScaleFactor = 1.0,
        ScaleExponent = 8.4,
        EnableMaxSizeControl = true,
        MaxSize = 0.3
      }
    },
    GUI = {
      Name = f.name,
      Path = CatalogRoot .. "/" .. f.region,
      Description = f.name .. ": " .. f.n .. " members, taxonomic type " .. f.tax .. " (Nesvorny 2026 catalog, family " .. f.id .. ")."
    }
  })
  if f.label then
    table.insert(nodes, {
      Identifier = "@P@FamilyLabel" .. f.id,
      Parent = Parent.Identifier,
      Transform = {
        Translation = {
          Type = "StaticTranslation",
          Position = { f.center[1] * AU, (f.center[2] * Scale + 0.1) * AU, f.center[3] * Scale * AU }
        }
      },
      Renderable = {
        Type = "RenderableLabel",
        Text = f.name,
        Color = f.color,
        FontSize = 70.0,
        Size = 7.4,
        MinMaxSize = { 1, 100 },
        BlendMode = "Additive",
        OrientationOption = "Camera View Direction"
      },
      GUI = { Name = f.name .. " Label", Path = CatalogRoot .. "/Labels", Focusable = false }
    })
  end
end

@GAIA_CODE@
-- Actions: show, hide or toggle the whole chart (points, axes and labels) by fading it in or out over a second. This
-- leaves each family's own Enabled switch alone, so the families you had on come back as they were.
local chartPrefixes = { @CHART@ }
local chartAxes = "@P@FamilyCatalogAxes"
local function chartCommand(mode)
  local value = mode == "show" and "1.0" or mode == "hide" and "0.0" or "t"
  local head = mode == "toggle" and ("local t = openspace.propertyValue('Scene." .. chartAxes ..
    ".Renderable.Fade') > 0.5 and 0.0 or 1.0 ") or ""
  local lines = {}
  for _, p in ipairs(chartPrefixes) do
    table.insert(lines, "openspace.setPropertyValue('Scene." .. p .. "*.Renderable.Fade', " .. value .. ", 1.0)")
  end
  return head .. table.concat(lines, " ")
end
local chartActions = {}
for _, mode in ipairs({ "show", "hide", "toggle" }) do
  table.insert(chartActions, {
    Identifier = "@ACTIONID@.chart." .. mode,
    Name = (mode == "show" and "Show " or mode == "hide" and "Hide " or "Toggle ") .. "@CHARTNAME@ chart",
    Command = chartCommand(mode),
    GuiPath = "/Asteroid Families/@CHARTPATH@",
    Documentation = "Fade the @CHARTNAME@ chart in or out",
    IsLocal = true
  })
end

-- Actions: make the chart's points larger or smaller by 25% each time (scale factor of every point cloud in this chart).
local pointIds = {}
for _, n in ipairs(nodes) do
  if n.Renderable and n.Renderable.Type == "RenderablePointCloud" then table.insert(pointIds, string.format("%q", n.Identifier)) end
end
local function sizeCommand(factor)
  return "for _, id in ipairs({ " .. table.concat(pointIds, ", ") .. " }) do " ..
    "local u = 'Scene.' .. id .. '.Renderable.Sizing.ScaleFactor' " ..
    "if openspace.hasSceneGraphNode(id) then openspace.setPropertyValueSingle(u, openspace.propertyValue(u) * " .. factor .. ") end end"
end
for _, s in ipairs({ { "larger", "Make @CHARTNAME@ chart points larger", 1.25 }, { "smaller", "Make @CHARTNAME@ chart points smaller", 0.8 } }) do
  table.insert(chartActions, {
    Identifier = "@ACTIONID@.chart.points." .. s[1],
    Name = s[2],
    Command = sizeCommand(s[3]),
    GuiPath = "/Asteroid Families/@CHARTPATH@",
    Documentation = s[2] .. " (25% per press)",
    IsLocal = true
  })
end

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(chartActions) do openspace.action.registerAction(a) end
end)

asset.onDeinitialize(function()
  for i = #chartActions, 1, -1 do openspace.action.removeAction(chartActions[i].Identifier) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i]) end
end)

for _, n in ipairs(nodes) do asset.export(n) end

asset.meta = {
  Name = "@META_NAME@",
  Description = "@META_DESC@",
  Author = "David Nesvorny; Gaia Collaboration (ESA/DPAC) for the Gaia layer",
  URL = "https://www2.boulder.swri.edu/~davidn/Proper25",
  License = "Paper: CC BY 4.0. Credit Nesvorny 2026, ApJS 283, 63, doi:10.3847/1538-4365/ae4bd4"
}
'''


if __name__ == "__main__":
    main()
