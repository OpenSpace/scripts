"""Build RenderableOrbitalKepler (SBDB format) orbits for the Nesvorny (2026) catalog families.

Counterpart of nesvorny_catalog.py (which makes the proper-element point clouds). Writes output/catalog-orbits/: one SBDB
CSV per family plus asteroid-family-catalog-orbits.asset. Same family ids, names, colors and belt-region grouping.
Orbital elements are osculating (not proper) elements:
  numbered members    rows copied from the SBDB files OpenSpace already synced (same as family_orbits.py)
  unnumbered members  JPL SBDB Query API dump of every unnumbered asteroid with 1.5 < a < 5.6 AU (--fetch saves it to
                      data/jpl/unnumbered.json), matched on the provisional designation (membership files give it
                      unpacked, e.g. 2003MF13 -> "2003 MF13")
  numbered since      members the catalog lists by provisional designation that have been numbered since: found by the
                      designation in the full name, "828743 (2005 JC81)", in the synced files or in the same JPL query
                      for numbered asteroids (data/jpl/numbered.json)
Members matching none of these (283 of 448,060) are left out and counted.
"""
import argparse
import json
import pathlib
import re
import urllib.parse
import urllib.request

import family_orbits as fo
import nesvorny_catalog as nc

HERE = pathlib.Path(__file__).parent
FIELDS = "full_name,pdes,epoch_cal,e,a,i,om,w,ma,per"


def fetch(path, ns):
    q = urllib.parse.urlencode({"fields": FIELDS, "sb-kind": "a", "sb-ns": ns, "full-prec": "1",
                                "sb-cdata": json.dumps({"AND": ["a|RG|1.5|5.6"]})})
    with urllib.request.urlopen("https://ssd-api.jpl.nasa.gov/sbdb_query.api?" + q, timeout=600) as r:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.read())


def pdes(designation):
    m = re.fullmatch(r"(\d{4})(\S+)", designation)
    return f"{m.group(1)} {m.group(2)}" if m else designation


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default=HERE / "data" / "nesvorny")
    p.add_argument("--jpl", default=HERE / "data" / "jpl", help="folder for the JPL dumps unnumbered.json, numbered.json")
    p.add_argument("--sync", default="C:/OpenSpace/OpenSpaceData/sync/http")
    p.add_argument("--output", default=HERE / "output" / "catalog-orbits")
    p.add_argument("--fetch", action="store_true", help="download the JPL dumps to --jpl first")
    a = p.parse_args()
    root, out, jpl = pathlib.Path(a.input), pathlib.Path(a.output), pathlib.Path(a.jpl)
    out.mkdir(parents=True, exist_ok=True)
    for ns, name in (("u", "unnumbered.json"), ("n", "numbered.json")):
        if a.fetch or not (jpl / name).exists():
            fetch(jpl / name, ns)

    numbered = {}
    for f in fo.latest_files(a.sync):
        for line in open(f, encoding="utf-8").read().splitlines()[1:]:
            m = re.match(r'"\s*(\d+)\s', line)
            if m:
                numbered.setdefault(int(m.group(1)), line)
    unnumbered = {}
    for name, pd, epoch, e, aa, i, om, w, ma, per in json.loads((jpl / "unnumbered.json").read_text())["data"]:
        if None not in (e, aa, i, om, w, ma, per):
            unnumbered.setdefault(pd, f'"{name.strip().replace(",", " ")}",{epoch},{e},{aa},{i},{om},{w},{ma},{per}')
    # Members numbered after the synced SBDB files were made: JPL's current numbered list, matched on the provisional
    # designation in the full name, e.g. "828743 (2005 JC81)"
    by_designation = {}
    for name, pd, epoch, e, aa, i, om, w, ma, per in json.loads((jpl / "numbered.json").read_text())["data"]:
        m = re.fullmatch(r"\s*(\d+)\s.*\((\S+ \S+)\)\s*", name)
        if m and None not in (e, aa, i, om, w, ma, per):
            by_designation.setdefault(m.group(2), f'"{name.strip().replace(",", " ")}",{epoch},{e},{aa},{i},{om},{w},{ma},{per}')
    for row in numbered.values():  # the synced files too: they hold these objects, the catalog just lists them by designation
        m = re.match(r'"\s*\d+\s.*\((\S+ \S+)\)\s*"', row)
        if m:
            by_designation.setdefault(m.group(1), row)
    print(len(numbered), "numbered,", len(unnumbered), "unnumbered and", len(by_designation), "orbits indexed by provisional designation")

    fams = nc.read_list(root)
    by_key = {(f["num"], f["name"]): fin for fin, f in fams.items()}
    by_name = {f["name"]: fin for fin, f in fams.items() if f["num"] == "-1"}
    skip = {("2344", "Xizang")}
    entries, used, total, missing = [], set(), 0, 0
    for path in sorted((root / "Membership").glob("*.fam3")):
        prefix, num, name = re.match(r"([a-z0-9]+)_(\d+)_(.+)\.fam3", path.name).groups()
        if (num, name) in skip:
            continue
        fin = by_key.get((num, name)) or by_name.get(name)
        if fin in used:
            fin = None
        info = fams.get(fin) or {"num": num, "name": name, "tax": "-"}
        used.add(fin)
        rows = []
        for line in path.read_text(errors="replace").splitlines():
            s = line.split()
            if len(s) < 9:
                continue
            total += 1
            row = numbered.get(int(s[-1])) if s[-1].isdigit() else (unnumbered.get(pdes(s[-1])) or by_designation.get(pdes(s[-1])))
            if row is None:
                missing += 1
            else:
                rows.append(row)
        if not rows:
            continue
        slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()
        ident = str(fin) if fin else f"x{prefix}{num}"
        file = f"{ident}_{slug}.csv"
        (out / file).write_text(fo.HEADER + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
        letter = info["tax"][0].upper() if info["tax"][0].isalpha() else "-"
        entries.append({"id": ident, "file": file, "name": f"{name} ({num})" if num != "0" else name, "fin": fin or 0,
                        "n": len(rows), "region": nc.REGIONS.get(fin // 1000, "Other") if fin else "Other",
                        "color": nc.COLORS.get(letter, nc.UNKNOWN)})
    entries.sort(key=lambda e: (e["fin"] == 0, e["fin"], e["name"]))
    kept = sum(e["n"] for e in entries)
    print(f"{len(entries)} families, {kept} of {total} members have orbits ({missing} not found)")

    rows = ",\n".join('  { id = %s, file = %s, name = %s, n = %d, region = %s, color = { %.2f, %.2f, %.2f } }' % (
        nc.lua_str(e["id"]), nc.lua_str(e["file"]), nc.lua_str(e["name"]), e["n"], nc.lua_str(e["region"]), *e["color"])
        for e in entries)
    (out / "asteroid-family-catalog-orbits.asset").write_text(ASSET.replace("@ROWS@", rows).replace(
        "@NFAM@", str(len(entries))).replace("@KEPT@", str(kept)).replace("@TOTAL@", str(total)), encoding="utf-8")


ASSET = r'''-- Nesvorny (2026) asteroid families as orbits (RenderableOrbitalKepler, SBDB format)
-- Family membership: Nesvorny et al. 2026, ApJS 283, 63 (CC BY 4.0). Orbital elements: JPL SBDB (osculating, each
-- object's own epoch), matched by number or provisional designation. Generated by catalog_orbits.py. Members the
-- SBDB data could not be matched to (@KEPT@ of @TOTAL@ matched) are left out. All nodes start disabled: enable a
-- family (or a belt-region folder) in the GUI. Colors follow the taxonomic complex, as in the point-cloud asset.
local transforms = asset.require("scene/solarsystem/sun/transforms")

local GuiRoot = "/Solar System/Small Bodies/Asteroid Families/Nesvorny 2026 Orbits"

local families = {
@ROWS@
}

local nodes = {}
for _, f in ipairs(families) do
  table.insert(nodes, {
    Identifier = "SSSB_NesvornyFamily" .. f.id,
    Parent = transforms.SunEclipJ2000.Identifier,
    Renderable = {
      Type = "RenderableOrbitalKepler",
      Enabled = false,
      Path = asset.resource(f.file),
      Format = "SBDB",
      SegmentQuality = 1,
      Color = f.color,
      TrailFade = 0.1,
      PointSizeExponent = 9.2,
      RenderSize = f.n -- must equal the number of rows in the CSV; a larger value reads past the end of the data
    },
    GUI = {
      Name = f.name,
      Path = GuiRoot .. "/" .. f.region,
      Focusable = false,
      Description = "Orbits of the " .. f.n .. " members of the " .. f.name .. " in the Nesvorny (2026) catalog. " ..
        "Osculating elements from JPL SBDB, so positions are the real ones, not the proper-element plot."
    }
  })
end

-- Actions: show / hide / toggle every family of a belt region, or all of them. Listed under "Nesvorny 2026 Orbits"
-- in the Actions panel. Toggle turns a region off if its first family is on, otherwise on.
local regions, order = {}, {}
for _, f in ipairs(families) do
  if not regions[f.region] then
    regions[f.region] = {}
    table.insert(order, f.region)
  end
  table.insert(regions[f.region], f.id)
end

local function command(ids, mode)
  local quoted = {}
  for _, id in ipairs(ids) do table.insert(quoted, string.format("%q", id)) end
  local uri = "'Scene.SSSB_NesvornyFamily' .. id .. '.Renderable.Enabled'"
  local value = mode == "show" and "true" or mode == "hide" and "false" or "state"
  local head = ""
  if mode == "toggle" then
    head = "local state = not openspace.propertyValue('Scene.SSSB_NesvornyFamily' .. ids[1] .. '.Renderable.Enabled') "
  end
  return "local ids = { " .. table.concat(quoted, ", ") .. " } " .. head ..
    "for _, id in ipairs(ids) do openspace.setPropertyValueSingle(" .. uri .. ", " .. value .. ") end"
end

local actions = {}
local function addActions(key, label, ids)
  for _, mode in ipairs({ "show", "hide", "toggle" }) do
    table.insert(actions, {
      Identifier = "nesvorny.orbits." .. key .. "." .. mode,
      Name = (mode == "show" and "Show " or mode == "hide" and "Hide " or "Toggle ") .. label,
      Command = command(ids, mode),
      GuiPath = "/Asteroid Families/Nesvorny 2026 Orbits",
      Documentation = "Show, hide or toggle the Nesvorny 2026 family orbits: " .. label,
      IsLocal = true
    })
  end
end
for _, r in ipairs(order) do
  addActions(string.lower((r:gsub("[^%w]+", "_"))), r, regions[r])
end
local all = {}
for _, f in ipairs(families) do table.insert(all, f.id) end
addActions("all", "all families", all)

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do openspace.action.registerAction(a) end
end)

asset.onDeinitialize(function()
  for i = #actions, 1, -1 do openspace.action.removeAction(actions[i].Identifier) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i]) end
end)

for _, n in ipairs(nodes) do asset.export(n) end

asset.meta = {
  Name = "Nesvorny 2026 Asteroid Families, Orbits",
  Description = "Orbits of the members of the @NFAM@ asteroid families in the Nesvorny (2026) catalog.",
  Author = "Nesvorny et al. (2026); orbital elements JPL SBDB",
  URL = "https://www2.boulder.swri.edu/~davidn/Proper25",
  License = "Paper: CC BY 4.0. Credit Nesvorny 2026, ApJS 283, 63, doi:10.3847/1538-4365/ae4bd4"
}
'''

if __name__ == "__main__":
    main()
