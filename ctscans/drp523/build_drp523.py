"""Convert DRP-523 (multimineral North Sea sandstone micro-CT) to OpenSpace assets.

Produces, in --out:
  volume/   RenderableTimeVaryingVolume data (float32 .rawvolume + .dictionary), transfer function
  points/   one CSV per mineral class (grain/pore interface voxels), r,g,b-free (colour via FixedColor)
  drp523_volume.asset, drp523_points.asset

Usage: python build_drp523.py <dir with block*.nc> --out <dir>
"""
import argparse
import glob
import os

import netCDF4
import numpy as np

VOXEL_MM = 0.00232072          # from the netCDF header (voxel_size_xyz, mm)
SCALE = 1e5                    # 1 mm of rock -> 100 m in the scene (camera cannot get closer than ~10 m); set by --scale
NLABELS = 9                    # classes 0..8 ; 0 = pore (24.4% ~ 23% porosity)
# Class names/colours follow the legend of Fig. 3b in the paper (Elsevier pii S0920410518304947, the paper linked from the DRP-523 record;
# gr3.jpg). ASSUMPTION: the legend order matches the label values 0..8 (consistent with abundances: label 2 = 42%
# = quartz+plagioclase; labels 6-8 are ~0.05% each). Verify against the archive docs if it matters.
NAMES = ["Pore", "Kaolinite", "Quartz+Plagioclase", "K-feldspar+Musc./Illite", "Mix",
         "Siderite", "Unclassified", "Pyrite", "Zircon"]
COLORS = [
    (0, 0, 0),         # 0 pore (not drawn)
    (60, 140, 60),     # 1 kaolinite (green)
    (235, 225, 70),    # 2 quartz+plagioclase (yellow)
    (215, 140, 50),    # 3 K-feldspar+muscovite/illite (orange)
    (150, 150, 165),   # 4 mix (grey)
    (90, 215, 235),    # 5 siderite (cyan)
    (105, 105, 120),   # 6 unclassified (dark grey)
    (230, 50, 210),    # 7 pyrite (magenta)
    (245, 245, 245),   # 8 zircon (black in the paper; white here so it shows on a black sky)
]


def load_volume(src):
    vol = np.zeros((1000, 1000, 1000), np.uint8)  # [z, y, x]
    z = 0
    for f in sorted(glob.glob(os.path.join(src, "block*.nc"))):
        ds = netCDF4.Dataset(f)
        a = ds["segmented"][:]
        vol[z:z + a.shape[0]] = a.view(np.uint8) if a.dtype == np.int8 else a
        z += a.shape[0]
        ds.close()
    assert z == 1000, z
    return vol


def _write_tf(path, keys):
    """keys: [(position 0..1, (r,g,b), alpha 0..255)]. width = size of the colour lookup table (OpenSpace
    default 512); it must be large or the narrow per-class steps get smeared."""
    with open(path, "w") as f:
        f.write("width 1024\nlower 0.0\nupper 1.0\n\n")
        for p, c, al in keys:
            f.write("mappingkey %.5f %d %d %d %d\n" % (p, *c, al))


def write_volume(vol, step, out, subdir="volume"):
    d = os.path.join(out, subdir)
    os.makedirs(d, exist_ok=True)
    v = vol[::step, ::step, ::step]
    n = v.shape[0]
    # RawVolumeReader reads x-fastest; our array is [z,y,x] C-order => already x-fastest.
    v.astype(np.float32).tofile(os.path.join(d, "drp523.rawvolume"))
    size_m = n * step * VOXEL_MM * 1e-3 * SCALE
    with open(os.path.join(d, "drp523.dictionary"), "w") as f:
        f.write(
            "return {Dimensions={%d,%d,%d},LowerDomainBound={0,0,0},"
            "UpperDomainBound={%.9g,%.9g,%.9g},MinValue=0,MaxValue=%d,"
            'Time="2026-01-01T00:00:00.000",VisUnit="class"}\n'
            % (n, n, n, size_m, size_m, size_m, NLABELS - 1)
        )
    N = NLABELS - 1
    pore = (215, 225, 240)
    # transfer.txt: opaque mineral map, pores shown pale (a block surface / cross-section like the paper's figs)
    cols = [pore] + COLORS[1:]
    keys = []
    for k in range(NLABELS):
        lo = 0.0 if k == 0 else (k - 0.5) / N + 0.0005
        hi = 1.0 if k == N else (k + 0.5) / N - 0.0005
        keys += [(lo, cols[k], 255), (hi, cols[k], 255)]
    _write_tf(os.path.join(d, "transfer.txt"), keys)
    # tf_translucent.txt: pores clear, minerals faint, so the interior shows through
    keys = [(0.0, (0, 0, 0), 0), (0.5 / N, (0, 0, 0), 0)]
    for k in range(1, NLABELS):
        keys += [((k - 0.45) / N, COLORS[k], 0), (k / N, COLORS[k], 14), ((k + 0.45) / N, COLORS[k], 0)]
    keys.sort(key=lambda t: t[0])
    _write_tf(os.path.join(d, "tf_translucent.txt"), keys)
    print("volume", v.shape, "size_m", size_m)
    return size_m


def write_points(vol, step, max_points, out, seed=0):
    d = os.path.join(out, "points")
    os.makedirs(d, exist_ok=True)
    v = vol[::step, ::step, ::step]
    solid = v != 0
    pore = ~solid
    # solid voxels with at least one pore 6-neighbour (interface voxels)
    near_pore = np.zeros_like(solid)
    for ax in range(3):
        for sh in (1, -1):
            s = np.roll(pore, sh, axis=ax)
            near_pore |= s
    iface = solid & near_pore
    zi, yi, xi = np.nonzero(iface)
    labels = v[zi, yi, xi]
    print("interface voxels", len(zi))
    if len(zi) > max_points:
        rng = np.random.default_rng(seed)
        keep = rng.choice(len(zi), max_points, replace=False)
        zi, yi, xi, labels = zi[keep], yi[keep], xi[keep], labels[keep]
    vox_m = step * VOXEL_MM * 1e-3 * SCALE
    counts = {}
    suffix = "_j%dk" % (max_points // 1000)
    rng_j = np.random.default_rng(seed + 1)
    for k in range(1, NLABELS):
        m = labels == k
        counts[k] = int(m.sum())
        if not m.any():
            continue
        pts = np.stack([xi[m], yi[m], zi[m]], 1).astype(np.float64)
        # Jitter every point randomly inside its voxel. Points on the exact voxel lattice line up into radial
        # moire streaks (and thin gaps along lattice planes) when seen in perspective along a lattice diagonal.
        pts = (pts + rng_j.uniform(0.0, 1.0, pts.shape)) * vox_m
        np.savetxt(os.path.join(d, "class%d%s.csv" % (k, suffix)), pts, fmt="%.9g",
                   delimiter=",", header="x,y,z", comments="")
    print("points per class", counts)
    return vox_m, counts


ASSET_VOL = """-- DRP-523 multimineral sandstone, volume rendering (generated)
local node = {
  Identifier = "DRP523Volume",
  Parent = "Root",
  BoundingSphere = %(bs).9g,
  InteractionSphere = %(bs).9g,
  Transform = { Translation = { Type = "StaticTranslation", Position = { -@HALF@, -@HALF@, -@HALF@ } } },
  Renderable = {
    Type = "RenderableTimeVaryingVolume",
    SourceDirectory = asset.resource("volume"),
    TransferFunction = asset.resource("volume/transfer.txt"),
    StepSize = 0.002,
    Brightness = 1.0,
    SecondsBefore = 1e10,
    SecondsAfter = 1e10,
    GridType = "Cartesian"
  },
  GUI = {
    Name = "DRP-523 Sandstone (Volume)",
    Path = "/Earth/Micro-CT",
    Description = "North Sea sandstone, 1000^3 voxels at 2.32 um (2.3 mm cube), mineral classes. Volume rendering."
  }
}

-- Slab actions (need the CartesianLowerBound/CartesianUpperBound properties of the volume module).
-- Stateless: the active axis is the one whose [lower, upper] range is narrowest, its centre and
-- thickness are read back from the properties (fractions of the cube side).
local function fwd(p) return (tostring(p):gsub("\\\\", "/")) end
local MAP = fwd(asset.resource("volume/transfer.txt"))
local FAINT = fwd(asset.resource("volume/tf_translucent.txt"))
local R = "Scene.DRP523Volume.Renderable."

local PRE = [[
local P = "Scene.DRP523Volume.Renderable."
local function bounds()
  return openspace.propertyValue(P .. "CartesianLowerBound"),
         openspace.propertyValue(P .. "CartesianUpperBound")
end
local function active()
  local lo, hi = bounds()
  local axis, width = 1, 2
  for i = 1, 3 do
    if hi[i] - lo[i] < width then axis, width = i, hi[i] - lo[i] end
  end
  return axis, (lo[axis] + hi[axis]) / 2, width
end
local function sliced() local _, _, w = active(); return w < 0.999 end
local function setSlab(axis, c, t)
  local h = t / 2
  c = math.max(h, math.min(1 - h, c))
  local lo, hi = { 0, 0, 0 }, { 1, 1, 1 }
  lo[axis], hi[axis] = c - h, c + h
  openspace.setPropertyValueSingle(P .. "CartesianLowerBound", lo)
  openspace.setPropertyValueSingle(P .. "CartesianUpperBound", hi)
end
local function slice(axis)
  local a, c, w = active()
  if not (sliced() and a == axis) then c, w = 0.5, 0.02 end
  setSlab(axis, c, w)
end
local function view(pos, up)
  openspace.navigation.setNavigationState({
    Anchor = "DRP523Volume", Position = pos, ReferenceFrame = "Root", Up = up
  })
end
-- Box ("chunk") of the volume around the camera. The node is centred on the origin, so with the camera
-- anchored on a DRP-523 node its position relative to the anchor maps straight to fractions of the cube.
local HALF = @HALF@
local function chunk(w)
  local s = openspace.navigation.getNavigationState("Root")
  if not string.find(s.Anchor, "^DRP523") then
    openspace.printWarning("DRP-523 chunk: focus a DRP-523 node first (anchor is " .. s.Anchor .. ")")
    return
  end
  local lo, hi = {}, {}
  for i = 1, 3 do
    local c = math.max(w, math.min(1 - w, (s.Position[i] + HALF) / (2 * HALF)))
    lo[i], hi[i] = c - w, c + w
  end
  openspace.setPropertyValueSingle(P .. "CartesianLowerBound", lo)
  openspace.setPropertyValueSingle(P .. "CartesianUpperBound", hi)
  openspace.setPropertyValueSingle(P .. "Enabled", true)
end
local function resizeChunk(f)
  local lo, hi = bounds()
  local nlo, nhi = {}, {}
  for i = 1, 3 do
    local c, w = (lo[i] + hi[i]) / 2, math.max(0.01, math.min(0.5, (hi[i] - lo[i]) / 2 * f))
    c = math.max(w, math.min(1 - w, c))
    nlo[i], nhi[i] = c - w, c + w
  end
  openspace.setPropertyValueSingle(P .. "CartesianLowerBound", nlo)
  openspace.setPropertyValueSingle(P .. "CartesianUpperBound", nhi)
end
]]

local function setTf(path)
  return "openspace.setPropertyValueSingle('" .. R .. "TransferFunctionPath', '" .. path .. "')"
end

local actions = {
  { "SliceX", "Slice: along X", "slice(1)" },
  { "SliceY", "Slice: along Y", "slice(2)" },
  { "SliceZ", "Slice: along Z", "slice(3)" },
  { "SliceForward", "Slice: move forward",
    "if sliced() then local a, c, w = active(); setSlab(a, c + 0.02, w) end" },
  { "SliceBack", "Slice: move back",
    "if sliced() then local a, c, w = active(); setSlab(a, c - 0.02, w) end" },
  { "SliceThicker", "Slice: thicker",
    "if sliced() then local a, c, w = active(); setSlab(a, c, math.min(1, w * 1.5)) end" },
  { "SliceThinner", "Slice: thinner",
    "if sliced() then local a, c, w = active(); setSlab(a, c, math.max(0.004, w / 1.5)) end" },
  { "SliceOff", "Slice: off (full block)",
    "openspace.setPropertyValueSingle(P .. 'CartesianLowerBound', { 0, 0, 0 }) " ..
    "openspace.setPropertyValueSingle(P .. 'CartesianUpperBound', { 1, 1, 1 })" },
  { "Chunk", "Chunk: volume box at camera position", "chunk(0.12)" },
  { "ChunkBigger", "Chunk: bigger", "resizeChunk(1.5)" },
  { "ChunkSmaller", "Chunk: smaller", "resizeChunk(1 / 1.5)" },
  { "ViewX", "View: along X", "view({ 420, 0, 0 }, { 0, 0, 1 })" },
  { "ViewY", "View: along Y", "view({ 0, 420, 0 }, { 0, 0, 1 })" },
  { "ViewZ", "View: along Z", "view({ 0, 0, 420 }, { 0, 1, 0 })" },
  { "TintMap", "Tint: opaque mineral map", setTf(MAP), true },
  { "TintFaint", "Tint: translucent (see inside)", setTf(FAINT), true }
}

-- Old x-only cut using the stock "Radius upper bound" (works without the new properties)
local legacy = {
  { "CutIn", "Cut (x only): move plane in", "openspace.setPropertyValueSingle('" .. R ..
    "RUpperBound', math.max(0.02, openspace.propertyValue('" .. R .. "RUpperBound') - 0.05))" },
  { "CutOut", "Cut (x only): move plane out", "openspace.setPropertyValueSingle('" .. R ..
    "RUpperBound', math.min(1.0, openspace.propertyValue('" .. R .. "RUpperBound') + 0.05))" },
  { "CutOff", "Cut (x only): off", "openspace.setPropertyValueSingle('" .. R .. "RUpperBound', 1.0)" }
}

local function register(list, path)
  for _, a in ipairs(list) do
    openspace.action.registerAction({
      Identifier = "drp523.volume." .. a[1], Name = a[2],
      Command = (a[4] and "" or PRE) .. a[3],
      GuiPath = path, IsLocal = true
    })
  end
end
local function unregister(list)
  for _, a in ipairs(list) do openspace.action.removeAction("drp523.volume." .. a[1]) end
end

asset.onInitialize(function()
  openspace.addSceneGraphNode(node)
  register(actions, "/DRP-523/Slice")
  register(legacy, "/DRP-523/Slice/Legacy")
end)
asset.onDeinitialize(function()
  unregister(legacy)
  unregister(actions)
  openspace.removeSceneGraphNode(node.Identifier)
end)
"""

ASSET_PTS = """-- DRP-523 multimineral sandstone, point cloud of grain/pore interface (generated)
local colors = {
%s}
local names = { %s}
local nodes = {}
for k, c in ipairs(colors) do
  table.insert(nodes, {
    Identifier = "DRP523Points" .. k,
    Parent = "Root",
    BoundingSphere = %(bs).9g,
    InteractionSphere = %(bs).9g,
    Transform = { Translation = { Type = "StaticTranslation", Position = { -@HALF@, -@HALF@, -@HALF@ } } },
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource("points/class" .. k .. "_jit.csv"),
      Unit = "m",
      Opacity = 1.0,
      Coloring = { FixedColor = c, EnableOutline = false },
      UseAdditiveBlending = false,
      SizeSettings = { ScaleFactor = %.9g, EnableMaxSizeControl = true, MaxSize = 4.0 }
    },
    GUI = {
      Name = "DRP-523 Points: " .. names[k],
      Path = "/Earth/Micro-CT/DRP-523 Points"
    }
  })
end

-- Actions ---------------------------------------------------------------------------------------
local PR = "Scene.DRP523Points1.Renderable."
local ALL = "Scene.DRP523Points*.Renderable."
local actions = {
  { "SizeUp", "Points: larger (max size)",
    "local v = openspace.propertyValue('" .. PR .. "Sizing.MaxSize') " ..
    "openspace.setPropertyValue('" .. ALL .. "Sizing.MaxSize', math.min(20, v * 1.5))" },
  { "SizeDown", "Points: smaller (max size)",
    "local v = openspace.propertyValue('" .. PR .. "Sizing.MaxSize') " ..
    "openspace.setPropertyValue('" .. ALL .. "Sizing.MaxSize', math.max(0.2, v / 1.5))" },
  { "ShowAll", "Points: show all minerals",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', true)" },
  { "HideAll", "Points: hide all", "openspace.setPropertyValue('" .. ALL .. "Enabled', false)" },
  -- switch between representations (a hidden/missing node is simply skipped)
  { "ShowPoints", "Show: points only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', true) " ..
    "for _, id in ipairs({ 'DRP523Volume', 'DRP523VolumeHiRes' }) do " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.' .. id .. '.Renderable.Enabled', false) end" },
  { "ShowVolume", "Show: volume (500^3) only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', false) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.DRP523VolumeHiRes.Renderable.Enabled', false) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.DRP523Volume.Renderable.Enabled', true)" },
  { "ShowVolumeHiRes", "Show: volume (full 1000^3) only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', false) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.DRP523Volume.Renderable.Enabled', false) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.DRP523VolumeHiRes.Renderable.Enabled', true)" },
  { "View", "Points: overview camera",
    "openspace.navigation.setNavigationState({ Anchor = 'DRP523Points1', " ..
    "Position = { 330, 330, 330 }, ReferenceFrame = 'Root', Up = { 0, 0, 1 } })" }
}
for k = 1, #names do
  local p = "Scene.DRP523Points" .. k .. ".Renderable.Enabled"
  table.insert(actions, {
    "Toggle" .. k, "Points: toggle " .. names[k],
    "local p = '" .. p .. "' openspace.setPropertyValueSingle(p, not openspace.propertyValue(p))"
  })
end

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "drp523.points." .. a[1], Name = a[2], Command = a[3],
      GuiPath = "/DRP-523/Points", IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("drp523.points." .. a[1]) end
  for _, n in ipairs(nodes) do openspace.removeSceneGraphNode(n.Identifier) end
end)
"""


def hires_asset(text, size_m):
    """The single-volume asset retargeted at volume_hires/ with its own identifiers."""
    return (text.replace("%(bs).9g", "%.9g" % (size_m * 0.75)).replace("@HALF@", "%.9g" % (size_m / 2))
            .replace("DRP523Volume", "DRP523VolumeHiRes")
            .replace('asset.resource("volume', 'asset.resource("volume_hires')
            .replace("drp523.volume.", "drp523.volumehires.")
            .replace("DRP-523 Sandstone (Volume)", "DRP-523 Sandstone (Volume, full 1000^3)")
            .replace("StepSize = 0.002", "StepSize = 0.001"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--vol-step", type=int, default=2, help="volume stride (2 -> 500^3 float32 = 500 MB)")
    ap.add_argument("--hires", action="store_true",
                    help="also write the full 1000^3 volume (4 GB) as volume_hires/ + drp523_volume_hires.asset")
    ap.add_argument("--skip-points", action="store_true", help="do not regenerate the point clouds")
    ap.add_argument("--pt-step", type=int, default=2, help="stride before extracting interface points")
    ap.add_argument("--max-points", type=int, default=8_000_000)
    ap.add_argument("--scale", type=float, default=SCALE, help="metres per real metre (default 1e5)")
    a = ap.parse_args()
    globals()["SCALE"] = a.scale
    os.makedirs(a.out, exist_ok=True)
    vol = load_volume(a.src)
    size_m = write_volume(vol, a.vol_step, a.out)
    with open(os.path.join(a.out, "drp523_volume.asset"), "w") as f:
        f.write(ASSET_VOL.replace("%(bs).9g", "%.9g" % (size_m * 0.75)).replace("@HALF@", "%.9g" % (size_m / 2)))
    if a.hires:
        write_volume(vol, 1, a.out, "volume_hires")
        with open(os.path.join(a.out, "drp523_volume_hires.asset"), "w") as f:
            f.write(hires_asset(ASSET_VOL, size_m))
    if not a.skip_points:
        vox_m, _ = write_points(vol, a.pt_step, a.max_points, a.out)
        cols = "".join("  { %.3f, %.3f, %.3f },\n" % tuple(c / 255 for c in COLORS[k])
                       for k in range(1, NLABELS))
        nm = "".join('"%s", ' % n for n in NAMES[1:])
        with open(os.path.join(a.out, "drp523_points.asset"), "w") as f:
            txt = ASSET_PTS.replace("%(bs).9g", "%.9g" % (size_m * 0.75)).replace("@HALF@", "%.9g" % (size_m / 2)) % (cols, nm, vox_m * 0.02)
            f.write(txt.replace("_jit.csv", "_j%dk.csv" % (a.max_points // 1000)))


if __name__ == "__main__":
    main()
