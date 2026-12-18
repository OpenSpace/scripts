"""Convert an Astromaterials 3D XCT TIFF stack (meteorite GRO 17049,8) to OpenSpace assets.

Produces, in --out:
  volume/              RenderableTimeVaryingVolume data (float32 .rawvolume + .dictionary), transfer functions
  points/              one CSV per density class (class-boundary voxels)
  gro17049_volume.asset, gro17049_points.asset

The data is grayscale density (no mineral labels), so the volume is drawn straight from the
reconstructed values with a colour ramp, and the point cloud is split into three density bands:
  1 low density  (plagioclase-like range)
  2 mid density  (pyroxene-like range)
  3 high density (dense phases: metal / sulfide / oxide)
The names are density bands, not confirmed mineral identifications.

Usage: python build_gro17049.py <dir with the *.tif stack> --out <dir>
"""
import argparse
import os

import numpy as np
from scipy import ndimage

from load_stack import load_stack

VOXEL_MM = 0.0172              # 17.2 um (scan parameters PDF)
SCALE = 1e4                    # 1 mm of rock -> 10 m in the scene (camera cannot get closer than ~10 m); set by --scale
VMIN, VMAX = 1500, 22000       # data window written to the volume (values are clipped to it)
T_SOLID, T_MID, T_DENSE = 6500, 12000, 18000   # class thresholds (raw 16-bit values)
NAMES = ["Void", "Low density (plagioclase-like)", "Mid density (pyroxene-like)",
         "High density (metal/sulfide/oxide)"]
COLORS = [(0, 0, 0), (100, 150, 230), (240, 165, 70), (255, 250, 150)]   # point colours per class


def _write_tf(path, keys):
    """keys: [(raw value, (r,g,b), alpha 0..255)]; width = colour lookup table size."""
    with open(path, "w") as f:
        f.write("width 1024\nlower 0.0\nupper 1.0\n\n")
        for v, c, al in keys:
            f.write("mappingkey %.5f %d %d %d %d\n" % ((v - VMIN) / (VMAX - VMIN), *c, al))


def write_extra_tfs(d):
    """Two more opaque density maps (same raw-value breakpoints as transfer.txt)."""
    raw = (6000, 7500, 9000, 11000, 12500, 15700, 17500, 18500, 22000)
    # grayscale like a CT slice: gray levels measured from a reference render (air 0, low phase ~49, mid ~95)
    gray = (0, 35, 49, 63, 73, 95, 130, 200, 255)
    _write_tf(os.path.join(d, "tf_gray.txt"),
              [(v, (g, g, g), 0 if i == 0 else 255) for i, (v, g) in enumerate(zip(raw, gray))])
    # natural colours, picked by eye from the photo-textured model: low = white, mid = brown, dense = pale gold
    nat = ((60, 55, 50), (150, 145, 138), (225, 222, 214), (205, 195, 175), (180, 155, 115), (140, 110, 70),
           (120, 95, 60), (240, 205, 110), (255, 245, 200))
    _write_tf(os.path.join(d, "tf_natural.txt"),
              [(v, c, 0 if i == 0 else 255) for i, (v, c) in enumerate(zip(raw, nat))])


def write_volume(vol, step, out, subdir="volume"):
    """Volume at 1/step resolution per axis. step > 1 averages each step^3 block (a plain stride would alias thin
    features such as cracks); the edge voxels that do not fill a whole block are dropped."""
    d = os.path.join(out, subdir)
    os.makedirs(d, exist_ok=True)
    nz, ny, nx = (s_ // step for s_ in vol.shape)
    # x is the fastest axis of vol[z, y, x] => already the order RawVolumeReader expects
    with open(os.path.join(d, "gro17049.rawvolume"), "wb") as f:
        for z0 in range(0, nz * step, 64 * step):
            z1 = min(nz * step, z0 + 64 * step)
            c = np.asarray(vol[z0:z1, :ny * step, :nx * step])
            if step > 1:
                c = c.reshape((z1 - z0) // step, step, ny, step, nx, step).mean(axis=(1, 3, 5), dtype=np.float32)
            np.clip(c, VMIN, VMAX).astype(np.float32).tofile(f)
    size = [n * step * VOXEL_MM * 1e-3 * SCALE for n in (nx, ny, nz)]
    with open(os.path.join(d, "gro17049.dictionary"), "w") as f:
        f.write("return {Dimensions={%d,%d,%d},LowerDomainBound={0,0,0},UpperDomainBound={%.9g,%.9g,%.9g},"
                'MinValue=%d,MaxValue=%d,Time="2026-01-01T00:00:00.000",VisUnit="xct"}\n'
                % (nx, ny, nz, *size, VMIN, VMAX))
    plag, pyx, pyx_edge, dense = (100, 150, 230), (240, 165, 70), (225, 190, 130), (255, 250, 190)
    # opaque density map (air and the ring artifacts below ~6000 are clear)
    _write_tf(os.path.join(d, "transfer.txt"), [
        (6000, (60, 90, 140), 0), (7500, (70, 105, 160), 255), (9000, plag, 255), (11000, (130, 165, 205), 255),
        (12500, pyx_edge, 255), (15700, pyx, 255), (17500, (245, 205, 110), 255), (18500, dense, 255),
        (22000, (255, 255, 255), 255)])
    # faint version: the interior shows through, dense grains stand out
    _write_tf(os.path.join(d, "tf_translucent.txt"), [
        (6000, plag, 0), (7500, plag, 3), (9000, plag, 4), (12500, pyx_edge, 3), (15700, pyx, 4),
        (17500, pyx, 4), (18500, dense, 30), (22000, (255, 255, 255), 40)])
    write_extra_tfs(d)
    print("volume", (nz, ny, nx), "size_m", size)
    return size


def classify(a):
    """Density class per voxel: 0 void, 1 low, 2 mid, 3 high."""
    return ((a >= T_SOLID).astype(np.uint8) + (a >= T_MID) + (a >= T_DENSE)).astype(np.uint8)


def class_map(vol, chunk=96):
    """Class volume. Class 1 is opened (removes 1-voxel shells): partial-volume voxels at the rock surface and
    along cracks fall in the low-density range and would otherwise paint a false low-density skin."""
    nz = vol.shape[0]
    cm = np.zeros(vol.shape, np.uint8)
    st = ndimage.generate_binary_structure(3, 1)
    halo = 2
    for z0 in range(0, nz, chunk):
        lo, hi = max(0, z0 - halo), min(nz, z0 + chunk + halo)
        c = classify(np.asarray(vol[lo:hi]))
        low = ndimage.binary_opening(c == 1, structure=st)
        c[(c == 1) & ~low] = 0
        cm[z0:min(nz, z0 + chunk)] = c[z0 - lo:z0 - lo + min(chunk, nz - z0)]
        print("  classify %d/%d" % (min(nz, z0 + chunk), nz), flush=True)
    return cm


def interface(cm, z0, z1):
    """Boolean mask over slices [z0, z1) of solid voxels with a 6-neighbour of a different class (a 1-slice halo
    is read on each side so chunk borders are exact), and the class values of those slices."""
    lo, hi = max(0, z0 - 1), min(cm.shape[0], z1 + 1)
    c = np.asarray(cm[lo:hi])
    diff = np.zeros(c.shape, bool)
    for ax in range(3):
        a = np.moveaxis(c, ax, 0)
        dd = np.moveaxis(diff, ax, 0)
        ne = a[1:] != a[:-1]
        dd[1:] |= ne
        dd[:-1] |= ne
    o, n = z0 - lo, z1 - z0
    mid = c[o:o + n]
    return (mid > 0) & diff[o:o + n], mid


def write_points(vol, max_points, out, chunk=96, seed=0):
    d = os.path.join(out, "points")
    os.makedirs(d, exist_ok=True)
    print("classifying ...", flush=True)
    cm = class_map(vol)
    nz = cm.shape[0]
    total = np.zeros(4, np.int64)
    for z0 in range(0, nz, chunk):
        f, mid = interface(cm, z0, min(nz, z0 + chunk))
        total += np.bincount(mid[f], minlength=4)
    print("interface voxels per class", total[1:].tolist(), flush=True)
    cap = max_points // 3
    p = np.minimum(1.0, cap / np.maximum(total, 1))   # rare classes are kept whole
    vox_m = VOXEL_MM * 1e-3 * SCALE
    suffix = "_j%dk" % (max_points // 1000)
    files = {}
    for k in (1, 2, 3):
        files[k] = open(os.path.join(d, "class%d%s.csv" % (k, suffix)), "w")
        files[k].write("x,y,z\n")
    rng = np.random.default_rng(seed)
    counts = {1: 0, 2: 0, 3: 0}
    for z0 in range(0, nz, chunk):
        f, mid = interface(cm, z0, min(nz, z0 + chunk))
        zi, yi, xi = np.nonzero(f)
        lab = mid[zi, yi, xi]
        keep = rng.random(len(zi)) < p[lab]
        zi, yi, xi, lab = zi[keep] + z0, yi[keep], xi[keep], lab[keep]
        for k in (1, 2, 3):
            m = lab == k
            if not m.any():
                continue
            pts = np.stack([xi[m], yi[m], zi[m]], 1).astype(np.float64)
            # jitter inside each voxel: points on the exact lattice make moire streaks in perspective
            pts = (pts + rng.uniform(0.0, 1.0, pts.shape)) * vox_m
            np.savetxt(files[k], pts, fmt="%.9g", delimiter=",")
            counts[k] += int(m.sum())
        print("  points %d/%d" % (min(nz, z0 + chunk), nz), flush=True)
    for fh in files.values():
        fh.close()
    print("points written per class", counts)
    return vox_m, counts, suffix


ASSET_VOL = r"""-- Antarctic meteorite GRO 17049,8 (polymict eucrite): X-ray CT volume (generated)
-- Data: NASA Astromaterials 3D (Acquisition & Curation Office, JSC); scan by M. Colbert, UT High-Resolution
-- X-ray CT Facility, 2019-09-12.
asset.require("./gro17049_center")
local node = {
  Identifier = "GRO17049Volume",
  Parent = "Root",
  BoundingSphere = @BS@,
  InteractionSphere = @BS@,
  Transform = { Translation = { Type = "StaticTranslation", Position = { -@HX@, -@HY@, -@HZ@ } } },
  Renderable = {
    Type = "RenderableTimeVaryingVolume",
    SourceDirectory = asset.resource("volume"),
    TransferFunction = asset.resource("volume/transfer.txt"),
    StepSize = @STEP@,
    -- A ray is cut off after MaxSteps samples: it must be able to cross the whole block
    -- (about sqrt(3) / StepSize steps), or parts of the volume vanish at some view angles.
    MaxSteps = @MAXSTEPS@,
    Brightness = 1.0,
    SecondsBefore = 1e10,
    SecondsAfter = 1e10,
    GridType = "Cartesian"
  },
  GUI = {
    Name = "GRO 17049,8 meteorite (Volume)",
    Path = "/Earth/Micro-CT",
    Description = "Antarctic eucrite GRO 17049,8, X-ray CT, @DIMS@ voxels at 17.2 um (31 x 20 x 32 mm). Grayscale density: low = plagioclase-like, mid = pyroxene-like, bright = dense phases. NASA Astromaterials 3D."
  }
}

-- Slab actions (need the CartesianLowerBound/CartesianUpperBound properties of the volume module).
-- Stateless: the active axis is the one whose [lower, upper] range is narrowest; its centre and
-- thickness are read back from the properties (fractions of the block side).
local function fwd(p) return (tostring(p):gsub("\\", "/")) end
local MAP = fwd(asset.resource("volume/transfer.txt"))
local FAINT = fwd(asset.resource("volume/tf_translucent.txt"))
local GRAY = fwd(asset.resource("volume/tf_gray.txt"))
local NATURAL = fwd(asset.resource("volume/tf_natural.txt"))
local R = "Scene.GRO17049Volume.Renderable."

local PRE = [[
local P = "Scene.GRO17049Volume.Renderable."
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
    Anchor = "GRO17049Volume", Position = pos, ReferenceFrame = "Root", Up = up
  })
end
-- Box ("chunk") of the volume around the camera. The node is centred on the origin, so with the camera
-- anchored on a GRO 17049,8 node its position relative to the anchor maps to fractions of each side.
local HALF = { @HX@, @HY@, @HZ@ }
local function chunk(w)
  local s = openspace.navigation.getNavigationState("Root")
  if not string.find(s.Anchor, "^GRO17049") then
    openspace.printWarning("GRO 17049,8 chunk: focus a GRO 17049,8 node first (anchor is " .. s.Anchor .. ")")
    return
  end
  local lo, hi = {}, {}
  for i = 1, 3 do
    local c = math.max(w, math.min(1 - w, (s.Position[i] + HALF[i]) / (2 * HALF[i])))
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
  { "Chunk", "Chunk: volume box at camera position", "chunk(0.1)" },
  { "ChunkBigger", "Chunk: bigger", "resizeChunk(1.5)" },
  { "ChunkSmaller", "Chunk: smaller", "resizeChunk(1 / 1.5)" },
  { "ViewX", "View: along X", "view({ @VIEW@, 0, 0 }, { 0, 0, 1 })" },
  { "ViewY", "View: along Y", "view({ 0, @VIEW@, 0 }, { 0, 0, 1 })" },
  { "ViewZ", "View: along Z", "view({ 0, 0, @VIEW@ }, { 0, 1, 0 })" },
  { "TintMap", "Tint: opaque density map", setTf(MAP), true },
  { "TintGray", "Tint: grayscale (CT-slice look)", setTf(GRAY), true },
  { "TintNatural", "Tint: natural colours", setTf(NATURAL), true },
  { "TintFaint", "Tint: translucent (see inside)", setTf(FAINT), true }
}

local function register(list, path)
  for _, a in ipairs(list) do
    openspace.action.registerAction({
      Identifier = "gro17049.volume." .. a[1], Name = a[2],
      Command = (a[4] and "" or PRE) .. a[3],
      GuiPath = path, IsLocal = true
    })
  end
end
local function unregister(list)
  for _, a in ipairs(list) do openspace.action.removeAction("gro17049.volume." .. a[1]) end
end

asset.onInitialize(function()
  openspace.addSceneGraphNode(node)
  register(actions, "/GRO 17049,8/Volume")
  -- Start as a cube cut from the middle (side = 80 scene units) so enabling the volume is cheap;
  -- the Slice off action restores the full block.
  local H, side = { @HX@, @HY@, @HZ@ }, 80
  local lo, hi = {}, {}
  for i = 1, 3 do
    local h = side / (4 * H[i])
    lo[i], hi[i] = 0.5 - h, 0.5 + h
  end
  openspace.setPropertyValueSingle("Scene.GRO17049Volume.Renderable.CartesianLowerBound", lo)
  openspace.setPropertyValueSingle("Scene.GRO17049Volume.Renderable.CartesianUpperBound", hi)
end)
asset.onDeinitialize(function()
  unregister(actions)
  openspace.removeSceneGraphNode(node.Identifier)
end)
"""

ASSET_PTS = r"""-- Antarctic meteorite GRO 17049,8 (polymict eucrite): point cloud of density-class boundaries (generated)
-- Data: NASA Astromaterials 3D (Acquisition & Curation Office, JSC); scan by M. Colbert, UT High-Resolution
-- X-ray CT Facility, 2019-09-12.
asset.require("./gro17049_center")
local colors = {
@COLORS@}
local names = { @NAMES@ }
local nodes = {}
for k, c in ipairs(colors) do
  table.insert(nodes, {
    Identifier = "GRO17049Points" .. k,
    Parent = "Root",
    BoundingSphere = @BS@,
    InteractionSphere = @BS@,
    Transform = { Translation = { Type = "StaticTranslation", Position = { -@HX@, -@HY@, -@HZ@ } } },
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource("points/class" .. k .. "@SUFFIX@.csv"),
      Unit = "m",
      -- Additive blending: points add up into a density glow and never hide each other (no depth writes).
      -- Plain alpha blending wrote depth, so the cloud went partly or fully dim depending on the view.
      Opacity = (k == 3) and 0.03 or 0.01,
      Coloring = { FixedColor = c, EnableOutline = false },
      UseAdditiveBlending = true,
      SizeSettings = { ScaleFactor = @SF@, EnableMaxSizeControl = true, MaxSize = (k == 3) and 0.3 or 0.1 }
    },
    GUI = {
      Name = "GRO 17049,8 Points: " .. names[k],
      Path = "/Earth/Micro-CT/GRO 17049,8 Points"
    }
  })
end

-- Actions ---------------------------------------------------------------------------------------
local PR = "Scene.GRO17049Points1.Renderable."
local ALL = "Scene.GRO17049Points*.Renderable."
local actions = {
  { "SizeUp", "Points: larger (max size)",
    "local v = openspace.propertyValue('" .. PR .. "Sizing.MaxSize') " ..
    "openspace.setPropertyValue('" .. ALL .. "Sizing.MaxSize', math.min(20, v * 1.5))" },
  { "SizeDown", "Points: smaller (max size)",
    "local v = openspace.propertyValue('" .. PR .. "Sizing.MaxSize') " ..
    "openspace.setPropertyValue('" .. ALL .. "Sizing.MaxSize', math.max(0.2, v / 1.5))" },
  { "ShowAll", "Points: show all density classes",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', true)" },
  { "HideAll", "Points: hide all", "openspace.setPropertyValue('" .. ALL .. "Enabled', false)" },
  -- switch between representations (a hidden/missing node is simply skipped)
  { "ShowPoints", "Show: points only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', true) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.GRO17049Volume.Renderable.Enabled', false)" },
  { "ShowVolume", "Show: volume only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', false) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.GRO17049Volume.Renderable.Enabled', true)" },
  { "View", "Points: overview camera",
    "openspace.navigation.setNavigationState({ Anchor = 'GRO17049Points1', " ..
    "Position = { @PV@, @PV@, @PV@ }, ReferenceFrame = 'Root', Up = { 0, 0, 1 } })" }
}
for k = 1, #names do
  local p = "Scene.GRO17049Points" .. k .. ".Renderable.Enabled"
  table.insert(actions, {
    "Toggle" .. k, "Points: toggle " .. names[k],
    "local p = '" .. p .. "' openspace.setPropertyValueSingle(p, not openspace.propertyValue(p))"
  })
end

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "gro17049.points." .. a[1], Name = a[2], Command = a[3],
      GuiPath = "/GRO 17049,8/Points", IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("gro17049.points." .. a[1]) end
  for _, n in ipairs(nodes) do openspace.removeSceneGraphNode(n.Identifier) end
end)
"""


def _gray_luts():
    raw = (6000, 7500, 9000, 11000, 12500, 15700, 17500, 18500, 22000)
    gray = (0, 35, 49, 63, 73, 95, 130, 200, 255)
    x = np.arange(65536)
    g = np.interp(x, raw, gray).round().astype(np.uint8)
    al = np.interp(x, (6000, 7500), (0, 255)).round().astype(np.uint8)   # same alpha ramp as the volume transfer function
    return g, al


def write_stack(vol, out, flip=True):
    """Full-resolution slice images along all three axes, RGBA PNG (grayscale as in tf_gray.txt, air transparent):
      stack/   z%04d.png  (rows = y,  cols = x)    planes of constant z
      stack_x/ x%04d.png  (rows = z,  cols = y)    planes of constant x
      stack_y/ y%04d.png  (rows = z,  cols = x)    planes of constant y
    flip: texture row 0 is drawn at the top (+y / +z) while the volume's row/z index 0 is at the low end."""
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    g, al = _gray_luts()
    nz, ny, nx = vol.shape
    vol = np.array(vol)      # into RAM: the x/y slices are strided reads

    def save(a, path):
        if flip:
            a = a[::-1]
        gg = g[a]
        Image.fromarray(np.stack([gg, gg, gg, al[a]], -1), "RGBA").save(path, compress_level=3)

    jobs = []
    for sub, letter, n, get in (("stack", "z", nz, lambda k: vol[k]),
                                ("stack_x", "x", nx, lambda k: vol[:, :, k]),
                                ("stack_y", "y", ny, lambda k: vol[:, k, :])):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
        jobs += [(os.path.join(out, sub, "%s%04d.png" % (letter, k + 1)), get, k) for k in range(n)]
    with ThreadPoolExecutor(8) as ex:
        for i, _ in enumerate(ex.map(lambda j: save(j[1](j[2]), j[0]), jobs)):
            if i % 500 == 0:
                print("  images %d/%d" % (i, len(jobs)), flush=True)
    print("slice images written:", len(jobs))
    return nx, ny, nz


ASSET_PLANES = r"""-- Antarctic meteorite GRO 17049,8 (polymict eucrite): full-resolution X-ray CT slice planes (generated)
-- Three planes (x, y, z) that move through the block; an action swaps the texture to the slice at the new position.
-- Data: NASA Astromaterials 3D (Acquisition & Curation Office, JSC); scan by M. Colbert, UT High-Resolution
-- X-ray CT Facility, 2019-09-12.
asset.require("./gro17049_center")
local function fwd(p) return (tostring(p):gsub("\\", "/")) end
local DIR = { x = fwd(asset.resource("stack_x")), y = fwd(asset.resource("stack_y")), z = fwd(asset.resource("stack")) }
local HX, HY, HZ = @HX@, @HY@, @HZ@

local function plane(axis, size, rotation, first)
  return {
    Identifier = "GRO17049Plane" .. string.upper(axis),
    Parent = "Root",
    Transform = {
      Translation = { Type = "StaticTranslation", Position = { 0, 0, 0 } },
      Rotation = { Type = "StaticRotation", Rotation = rotation }
    },
    Renderable = {
      Type = "RenderablePlaneImageLocal",
      Enabled = false,
      Size = size,                                  -- half extents: the plane spans -Size..+Size
      Texture = DIR[axis] .. "/" .. axis .. first .. ".png",
      Opacity = 1.0
    },
    GUI = { Name = "GRO 17049,8 slice plane " .. string.upper(axis), Path = "/Earth/Micro-CT/GRO 17049,8 Slice Planes" }
  }
end
local nodes = {
  plane("x", { HY, HZ }, { math.pi / 2, 0, math.pi / 2 }, "0001"),
  plane("y", { HX, HZ }, { math.pi / 2, 0, 0 }, "0001"),
  plane("z", { HX, HY }, { 0, 0, 0 }, "0001")
}

-- Actions. The current slice of each axis lives in Lua globals so the actions can step through the stack.
local PRE = "local DIR = { x = '" .. DIR.x .. "', y = '" .. DIR.y .. "', z = '" .. DIR.z .. "' }\n" .. [==[
local VOX = @VOX@
local H = { x = @HX@, y = @HY@, z = @HZ@ }
local N = { x = @NX@, y = @NY@, z = @NZ@ }
local IDX = { x = 1, y = 2, z = 3 }
local function node(a) return "Scene.GRO17049Plane" .. string.upper(a) end
-- OpenSpace's Lua forbids reading or creating undeclared globals, so the per-axis state is one table kept in _G
-- through rawget/rawset (which bypass that check); it survives between actions.
local function state()
  local S = rawget(_G, "GRO17049_STATE")
  if not S then S = { I = {}, AX = nil } rawset(_G, "GRO17049_STATE", S) end
  return S
end
local function show(a, i)
  i = math.max(1, math.min(N[a], math.floor(i + 0.5)))
  local pos = { 0, 0, 0 }
  pos[IDX[a]] = (i - 0.5) * VOX - H[a]
  openspace.setPropertyValueSingle(node(a) .. ".Renderable.Texture", DIR[a] .. string.format("/%s%04d.png", a, i))
  openspace.setPropertyValueSingle(node(a) .. ".Translation.Position", pos)
  openspace.setPropertyValueSingle(node(a) .. ".Renderable.Enabled", true)
  local S = state()
  S.I[a] = i
  S.AX = a
end
local function cur(a) return state().I[a] or math.floor(N[a] / 2) end
local function narrow()          -- axis of the volume's slab cut (the narrowest range), its centre fraction and width
  local P = "Scene.GRO17049Volume.Renderable."
  local lo, hi = openspace.propertyValue(P .. "CartesianLowerBound"), openspace.propertyValue(P .. "CartesianUpperBound")
  local ax, w = 1, 2
  for k = 1, 3 do if hi[k] - lo[k] < w then ax, w = k, hi[k] - lo[k] end end
  return ({ "x", "y", "z" })[ax], (lo[ax] + hi[ax]) / 2, w
end
]==]

-- Button colours in the actions panel: X red, Y green, Z blue. The per-axis actions are the only ones
-- whose identifier starts with X, Y or Z, so the colour is picked from that first letter.
local COLORS = { x = { 0.85, 0.25, 0.25, 1.0 }, y = { 0.25, 0.65, 0.30, 1.0 }, z = { 0.30, 0.45, 0.90, 1.0 } }

local actions = {}
for _, a in ipairs({ "x", "y", "z" }) do
  local A = string.upper(a)
  table.insert(actions, { A .. "Next", "Plane " .. A .. ": next slice", "show('" .. a .. "', cur('" .. a .. "') + 1)" })
  table.insert(actions, { A .. "Prev", "Plane " .. A .. ": previous slice", "show('" .. a .. "', cur('" .. a .. "') - 1)" })
  table.insert(actions, { A .. "Next10", "Plane " .. A .. ": forward 10 slices", "show('" .. a .. "', cur('" .. a .. "') + 10)" })
  table.insert(actions, { A .. "Prev10", "Plane " .. A .. ": back 10 slices", "show('" .. a .. "', cur('" .. a .. "') - 10)" })
  table.insert(actions, { A .. "Middle", "Plane " .. A .. ": show, middle slice", "show('" .. a .. "', N['" .. a .. "'] / 2)" })
  table.insert(actions, { A .. "AtCamera", "Plane " .. A .. ": slice at camera position",
    "local s = openspace.navigation.getNavigationState('Root') " ..
    "if not string.find(s.Anchor, '^GRO17049') then " ..
    "openspace.printWarning('GRO 17049,8 planes: focus a GRO 17049,8 node first (anchor is ' .. s.Anchor .. ')') return end " ..
    "show('" .. a .. "', (s.Position[IDX['" .. a .. "']] + H['" .. a .. "']) / VOX + 0.5)" })
  table.insert(actions, { A .. "Off", "Plane " .. A .. ": hide",
    "openspace.setPropertyValueSingle(node('" .. a .. "') .. '.Renderable.Enabled', false)" })
end
-- links to the volume's slab cut: the plane follows the narrowest cut on whichever axis it is
table.insert(actions, { "MatchCut", "Planes: slice at volume cut",
  "local a, c, w = narrow() " ..
  "if w > 0.999 then openspace.printWarning('GRO 17049,8 planes: the volume has no cut (use Slice: along X/Y/Z first)') return end " ..
  "show(a, c * N[a] + 0.5)" })
table.insert(actions, { "CutHere", "Volume: cut at the current plane",
  "local a = state().AX or 'z' local c, h = (cur(a) - 0.5) / N[a], 0.01 " ..
  "local lo, hi = { 0, 0, 0 }, { 1, 1, 1 } lo[IDX[a]], hi[IDX[a]] = math.max(0, c - h), math.min(1, c + h) " ..
  "local P = 'Scene.GRO17049Volume.Renderable.' " ..
  "openspace.setPropertyValueSingle(P .. 'CartesianLowerBound', lo) " ..
  "openspace.setPropertyValueSingle(P .. 'CartesianUpperBound', hi) " ..
  "openspace.setPropertyValueSingle(P .. 'Enabled', true)" })
table.insert(actions, { "ShowAll", "Planes: show all three (current slices)",
  "for _, a in ipairs({ 'x', 'y', 'z' }) do show(a, cur(a)) end" })
table.insert(actions, { "AllOff", "Planes: hide all",
  "for _, a in ipairs({ 'x', 'y', 'z' }) do openspace.setPropertyValueSingle(node(a) .. '.Renderable.Enabled', false) end" })
table.insert(actions, { "Only", "Show: planes only (hide points and volume)",
  "pcall(openspace.setPropertyValue, 'Scene.GRO17049Points*.Renderable.Enabled', false) " ..
  "pcall(openspace.setPropertyValueSingle, 'Scene.GRO17049Volume.Renderable.Enabled', false) " ..
  "show(state().AX or 'z', cur(state().AX or 'z'))" })

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "gro17049.planes." .. a[1], Name = a[2], Command = PRE .. a[3],
      GuiPath = "/GRO 17049,8/Slice planes", IsLocal = true,
      Color = COLORS[string.lower(string.sub(a[1], 1, 1))]
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("gro17049.planes." .. a[1]) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
  rawset(_G, "GRO17049_STATE", nil)
end)
"""


ASSET_CENTER = r"""-- Antarctic meteorite GRO 17049,8: a fixed focus point at the exact centre of the CT block (generated)
-- Required by the points, volume and slice-plane assets, so whichever of them is loaded has a stable camera target
-- (the slice planes themselves move, so they make poor focus nodes).
local node = {
  Identifier = "GRO17049Center",
  Parent = "Root",
  BoundingSphere = @BS@,
  InteractionSphere = @BS@,
  GUI = {
    Name = "GRO 17049,8 (centre of the block)",
    Path = "/Earth/Micro-CT",
    Description = "Focus point at the centre of the GRO 17049,8 XCT block (31 x 20 x 32 mm, shown at 10 m per mm)."
  }
}

local actions = {
  { "Focus", "Focus: centre of the block", "openspace.navigation.setFocus('GRO17049Center')" },
  { "FlyTo", "Fly to: centre of the block", "openspace.navigation.flyTo('GRO17049Center', 2.0)" }
}

asset.onInitialize(function()
  openspace.addSceneGraphNode(node)
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "gro17049.center." .. a[1], Name = a[2], Command = a[3],
      GuiPath = "/GRO 17049,8", IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("gro17049.center." .. a[1]) end
  openspace.removeSceneGraphNode(node.Identifier)
end)
"""


def fill(text, size, **kw):
    sx, sy, sz = size
    longest = max(size)
    kw.update(BS="%.9g" % (0.75 * longest), HX="%.9g" % (sx / 2), HY="%.9g" % (sy / 2), HZ="%.9g" % (sz / 2),
              VIEW="%.0f" % (1.8 * longest), PV="%.0f" % (1.4 * longest))
    for k, v in kw.items():
        text = text.replace("@%s@" % k, str(v))
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default=None, help="path of a cached .npy of the stack")
    ap.add_argument("--vol-step", type=int, nargs="+", default=[1],
                    help="volume tiers: 1 = full resolution (16 GB, volume/), N = 1/N per axis (volume_stepN/ + gro17049_volume_stepN.asset)")
    ap.add_argument("--skip-volume", action="store_true")
    ap.add_argument("--skip-points", action="store_true")
    ap.add_argument("--stack", action="store_true", help="write the full-resolution slice images (x, y, z) and the slice-plane asset")
    ap.add_argument("--assets-only", action="store_true", help="only (re)write the .asset files, not the data")
    ap.add_argument("--no-flip", action="store_true", help="do not flip the slice images vertically")
    ap.add_argument("--max-points", type=int, default=9_000_000, help="total, split over the 3 classes")
    ap.add_argument("--scale", type=float, default=SCALE, help="scene metres per real metre (default 1e4)")
    a = ap.parse_args()
    globals()["SCALE"] = a.scale
    os.makedirs(a.out, exist_ok=True)
    vol = load_stack(a.src, a.cache)
    nz, ny, nx = vol.shape
    size = [n * VOXEL_MM * 1e-3 * SCALE for n in (nx, ny, nz)]
    do_data = not a.assets_only
    vox = VOXEL_MM * 1e-3 * SCALE

    def put(name, text):
        with open(os.path.join(a.out, name), "w", newline="") as f:
            f.write(text)

    put("gro17049_center.asset", fill(ASSET_CENTER, size))
    for st in a.vol_step:
        sub = "volume" if st == 1 else "volume_step%d" % st
        if do_data and not a.skip_volume:
            write_volume(vol, st, a.out, sub)
        n = [s_ // st for s_ in (nx, ny, nz)]
        tsize = [k * st * vox for k in n]
        step_txt = "%.5f" % (1.0 / max(n))
        # a ray must be able to cross the block diagonal: sqrt(3) / StepSize samples (+5 %)
        txt = fill(ASSET_VOL, tsize, STEP=step_txt, MAXSTEPS=int(3 ** 0.5 / float(step_txt) * 1.05) + 1,
                   DIMS="%dx%dx%d" % tuple(n))
        if st != 1:
            txt = (txt.replace('asset.resource("volume', 'asset.resource("%s' % sub)
                   .replace("GRO 17049,8 meteorite (Volume)", "GRO 17049,8 meteorite (Volume, 1/%d resolution)" % st))
        put("gro17049_volume.asset" if st == 1 else "gro17049_volume_step%d.asset" % st, txt)
    if a.stack:
        write_stack(vol, a.out, flip=not a.no_flip)
    if a.stack or a.assets_only:
        put("gro17049_planes.asset", fill(ASSET_PLANES, size, NX=nx, NY=ny, NZ=nz, VOX="%.9g" % vox))
    if do_data and not a.skip_points:
        write_points(vol, a.max_points, a.out)
    cols = "".join("  { %.3f, %.3f, %.3f },\n" % tuple(c / 255 for c in COLORS[k]) for k in (1, 2, 3))
    nm = ", ".join('"%s"' % NAMES[k] for k in (1, 2, 3))
    if not a.skip_points:
        put("gro17049_points.asset", fill(ASSET_PTS, size, COLORS=cols, NAMES=nm,
                                           SUFFIX="_j%dk" % (a.max_points // 1000), SF="%.9g" % (vox * 0.04)))


if __name__ == "__main__":
    main()
