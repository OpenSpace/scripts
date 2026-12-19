"""Collect every asset the Asteroid Families panel can load into one folder, user/data/assets/asteroid-family-explorer/, so it can be zipped and shared.
Folder names are kept exactly as they are in the user assets, so the relative asset.require() paths between them (e.g. the orbit asset's
../gaia-asteroid-families/...) keep working. Run build_webpanel.py afterwards (or before: it writes explorer/webpanel too)."""
import shutil, pathlib, sys
UA = pathlib.Path("C:/OpenSpace/OpenSpaceData/user/data/assets")
DEST = UA/"asteroid-family-explorer"
FOLDERS = [
    # the point-cloud chart (gaia-nesvorny-combined) is split into three assets below: chart core + Nesvorny layer + Gaia layer
    "gaia-asteroid-families",            # Gaia DR4 orbits
    "asteroid-family-catalog-orbits",    # Nesvorny 2026 orbits
    "rubin-observed-asteroids",
    "asteroid-family-resplanes", "asteroid-family-resrings", "asteroid-family-resbands", "asteroid-family-sheetplanes",
    "asteroid-family-wallspheres", "asteroid-family-markers", "asteroid-family-phocaeafits",
]
README = """Asteroid Family Explorer
========================
Install: unzip so that this folder sits at  <OpenSpace>/user/data/assets/asteroid-family-explorer/
and copy  webpanel/  to  <OpenSpace>/user/webpanels/asteroid-families/  (the web GUI serves panels from there).
Then open "Asteroid Families" from the web GUI's panel menu. Every dataset has a Load button in the panel; nothing is loaded up front.
Each sub-folder is an OpenSpace asset. The two points layers (asteroid-family-points-gaia / -nesvorny) require asteroid-family-chart (parent node, axes,
actions) by relative path, so keep the folder names; a dataset's files are only read when its asset is loaded.
Data: Nesvorny (2026) ApJS 283, 63, doi:10.3847/1538-4365/ae4bd4 (CC BY 4.0); Gaia DR4; JPL SBDB orbits; Rubin Observatory observations.
"""
for stale in ("gaia-nesvorny-combined", "gaia-nesvorny-combined-orbits"):      # earlier layout, superseded by the split below
    if (DEST/stale).is_dir(): shutil.rmtree(DEST/stale)

def split_chart():
    """Split gaia-nesvorny-combined.asset into asteroid-family-chart (parent, focus, axes, labels, actions), asteroid-family-points-nesvorny
    and asteroid-family-points-gaia, so a dataset's CSVs are only read when its layer is loaded. Node identifiers stay unchanged."""
    import re
    src = UA/"gaia-nesvorny-combined"; t = (src/"gaia-nesvorny-combined.asset").read_text(encoding="utf8")
    cut = lambda a, b=None: t[t.index(a):(t.index(b) if b else len(t))]
    header = cut("-- Gaia DR4 asteroid families", "local transforms")
    fam_tbl = cut("local families = {", "local GuiRoot")
    core = cut("local GuiRoot", "for _, f in ipairs(families) do")
    fam_loop = cut("for _, f in ipairs(families) do", "-- Gaia DR4 layer")
    gaia = cut("-- Gaia DR4 layer", "-- Actions: show")
    actions = cut("-- Actions: show")
    fam_ids = re.findall(r'\{ id = "(\d+)", file', fam_tbl); gaia_ids = re.findall(r'\{ id = "(\w+)", file', gaia)
    ids = ", ".join('"CombinedFamily%s"' % i for i in fam_ids) + ", " + ", ".join('"CombinedGaia%s"' % i for i in gaia_ids)
    # the size actions used to scan the node list of the one big asset; now they scan every id either layer could add (hasSceneGraphNode skips the rest)
    old = actions[actions.index("local pointIds = {}"):actions.index("local function sizeCommand")]
    actions = actions.replace(old, "local pointIds = { " + ids + " }\n")
    actions = actions.replace("openspace.setPropertyValue('Scene.\" .. p .. \"*.Renderable.Fade', \" .. value .. \", 1.0)",
                              "pcall(openspace.setPropertyValue, 'Scene.\" .. p .. \"*.Renderable.Fade', \" .. value .. \", 1.0)")
    assert "pcall(openspace.setPropertyValue" in actions, "fade command not patched"
    req = 'local transforms = asset.require("scene/solarsystem/sun/transforms")\n'
    consts = 'local AU = 149597870700.0\nlocal Scale = 1.0\n'
    guiroots = 'local GuiRoot = "/Solar System/Small Bodies/Asteroid Families/Gaia + Nesvorny 2026 Combined"\nlocal CatalogRoot = GuiRoot .. "/Nesvorny 2026"\nlocal ParentId = "CombinedFamilyCatalog"\n'
    tail = """asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
end)
asset.onDeinitialize(function()
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i]) end
end)
for _, n in ipairs(nodes) do asset.export(n) end
"""
    def meta(name, desc):
        return 'asset.meta = {\n  Name = "%s",\n  Description = "%s",\n  Author = "David Nesvorny; Gaia Collaboration (ESA/DPAC) for the Gaia layer",\n  URL = "https://www2.boulder.swri.edu/~davidn/Proper25",\n  License = "Paper: CC BY 4.0. Credit Nesvorny 2026, ApJS 283, 63, doi:10.3847/1538-4365/ae4bd4"\n}\n' % (name, desc)
    # core: everything up to the family loop, then the chart actions and the registration of its nodes
    core_actions = actions[:actions.index("asset.onInitialize")]
    core_asset = (header + req + consts + "\n" + core + core_actions + """asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(chartActions) do openspace.action.registerAction(a) end
end)
asset.onDeinitialize(function()
  for i = #chartActions, 1, -1 do openspace.action.removeAction(chartActions[i].Identifier) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i]) end
end)
for _, n in ipairs(nodes) do asset.export(n) end
""" + meta("Asteroid Family chart: parent, axes and actions", "Parent node, focus target, axes, axis labels and show/hide/point-size actions shared by the Nesvorny and Gaia point layers. Load a layer asset, which requires this one."))
    layer_req = req + 'asset.require("../asteroid-family-chart/asteroid-family-chart")\n'
    def layer(table_and_loop, name, desc):
        body = (header + layer_req + consts + guiroots + "\nlocal nodes = {}\n\n" + table_and_loop).replace("Parent.Identifier", "ParentId")
        return body + "\n" + tail + "\n" + meta(name, desc)
    nes_asset = layer(fam_tbl + fam_loop, "Asteroid Families: Nesvorny 2026 points", "The 334 families of the Nesvorny (2026) catalog as points in proper-element space (a_p, e_p, sin i_p).")
    gaia_asset = layer(gaia, "Asteroid Families: Gaia DR4 points", "Gaia DR4 families (Eos, Koronis, Massalia, Scania) and non-family asteroids as points in proper-element space.")
    nes_files = re.findall(r'file = "([^"]+)"', fam_tbl); gaia_files = re.findall(r'file = "([^"]+)"', gaia)
    for name, text, files in (("asteroid-family-chart", core_asset, []), ("asteroid-family-points-nesvorny", nes_asset, nes_files), ("asteroid-family-points-gaia", gaia_asset, gaia_files)):
        d = DEST/name; d.mkdir(parents=True, exist_ok=True)
        (d/(name + ".asset")).write_text(text, encoding="utf8")
        for f in files: shutil.copy(src/f, d/f)
        print(f"{name}: {len(files)} data files")
split_chart()
for f in FOLDERS:
    src = UA/f
    if not src.is_dir(): sys.exit(f"missing {src}")
    shutil.copytree(src, DEST/f, dirs_exist_ok=True)
    print(f"{f}: {sum(1 for _ in (DEST/f).rglob('*') if _.is_file())} files")
(DEST/"README.txt").write_text(README, encoding="utf8")
print("deployed to", DEST, f"{sum(p.stat().st_size for p in DEST.rglob('*') if p.is_file())/1e6:.0f} MB")
