"""Convert a micro-CT / XCT scan to OpenSpace assets: one script, one preset per dataset.

    python ctscan_to_openspace.py drp523   <dir with block*.nc>  --out <dir>
    python ctscan_to_openspace.py gro17049 <dir with *.tif>      --out <dir> [--cache stack.npy]

Output (in --out; <p> is the preset's file prefix, e.g. drp523 / gro17049):
  <p>_center.asset              fixed focus node at the middle of the block (the other assets require it)
  <p>_volume[_stepN].asset      RenderableTimeVaryingVolume, one asset per resolution tier (same node id: load one)
  volume[_stepN]/               float32 .rawvolume + .dictionary + transfer functions (transfer.txt, tf_*.txt)
  <p>_axes.asset                wireframe of the block, scale bars and size labels (mm), "Axes: show / hide" action
  <p>.asset                     meta asset: requires all of the above, so a profile needs only this one
  <p>_points.asset, points/     class-boundary point clouds, one CSV per class
  <p>_planes.asset, stack*/     (--stack) full-resolution slice images along x, y, z, and three moving planes

All three share the same action set (slab cuts, chunk, views, tints, plane stepping, show/hide), registered
under "/<TITLE>/Volume", ".../Points", ".../Slice planes".

The two kinds of data differ, and the preset says how:
  labels   segmented mineral map (DRP-523): voxel value = class id. Volume is the class id itself (strided when
           downsampled, since averaging ids is meaningless); points are the solid voxels touching a pore.
  density  reconstructed grey values (GRO 17049,8): volume is the clipped grey value (block-averaged when
           downsampled); the classes are density bands cut by thresholds; points are the voxels where the band
           changes.

To add a dataset: write a loader, fill in a Preset (see PRESETS) and add it to the dict.
"""
import argparse
import glob
import math
import os
import re
from dataclasses import dataclass, field

import numpy as np

# -------------------------------------------------------------------------------------------------
# Presets
# -------------------------------------------------------------------------------------------------


@dataclass
class Preset:
    key: str                        # command-line name and file prefix ("drp523")
    ident: str                      # scene-graph identifier prefix ("DRP523": DRP523Volume, DRP523Points1, ...)
    title: str                      # GUI group / display name ("DRP-523")
    subject: str                    # one-line description of the sample, for node descriptions
    credit: list                    # comment lines written at the top of every asset
    voxel_mm: float
    scale: float                    # scene metres per real metre; 1 mm of rock -> scale * 1e-3 m (camera stops at ~10 m)
    kind: str                       # "labels" | "density"
    classes: list                   # [(name, (r, g, b))] indexed by class id; id 0 = pore / void (not drawn as points)
    vmin: float                     # data window written to the volume (values are clipped to it)
    vmax: float
    vis_unit: str
    reduce: str                     # how a downsampled volume is made: "stride" | "mean"
    interface: str                  # points are solid voxels with a neighbour that is: "void" | "other class"
    default_tiers: list
    default_points: int
    balance: str                    # points per class: "even" (rare classes kept whole) | "proportional"
    point_style: dict               # opacity / maxsize (Lua expressions), additive (bool), size (ScaleFactor)
    start_cut: float                # side (scene units) of the cube the volume starts as; 0 = whole block
    dtype: object                   # dtype of the loaded array
    loader: object = None           # (src, cache) -> array [z, y, x]
    thresholds: tuple = ()          # density only: class boundaries in raw values
    open_class: int = 0             # density only: class whose 1-voxel shells are removed (partial-volume skin)
    tf_raw: tuple = ()              # density only: transfer-function breakpoints
    default_tf: str = "transfer"    # transfer function the volume starts with (a name from tf_actions)
    plane_tf: str = "map"           # which transfer function colours the slice images
    description: str = ""           # long description of what the colours mean
    tf_builder: object = None       # (preset) -> {name: [(raw, (r, g, b), alpha)]}; "map" is written as transfer.txt
    tf_actions: list = field(default_factory=list)   # [(action id, label, tf name)]

    @property
    def n_classes(self):
        return len(self.classes)

    @property
    def lower(self):
        return self.ident.lower()


def load_netcdf_blocks(src, cache=None):
    """DRP-523: netCDF3 blocks 'block*.nc' with a 'segmented' int8 variable, stitched along z."""
    import netCDF4
    parts = []
    for f in sorted(glob.glob(os.path.join(src, "block*.nc"))):
        ds = netCDF4.Dataset(f)
        a = np.ma.getdata(ds["segmented"][:])
        parts.append(a.view(np.uint8) if a.dtype == np.int8 else a.astype(np.uint8))
        ds.close()
    if not parts:
        raise SystemExit("no block*.nc found in " + src)
    vol = np.concatenate(parts, axis=0)
    if vol.shape != (1000, 1000, 1000):
        raise SystemExit("expected 1000^3 voxels, got %s" % (vol.shape,))
    return vol


def load_tiff_stack(src, cache=None):
    """GRO 17049,8: one 16-bit TIFF per z slice, read in parallel, optionally cached as one .npy."""
    from concurrent.futures import ThreadPoolExecutor

    import tifffile
    if cache and os.path.exists(cache):
        return np.load(cache, mmap_mode="r")
    files = sorted(glob.glob(os.path.join(src, "*.tif")))
    if not files:
        raise SystemExit("no *.tif found in " + src)
    first = tifffile.imread(files[0])
    vol = np.empty((len(files),) + first.shape, first.dtype)

    def rd(i):
        vol[i] = tifffile.imread(files[i])
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(rd, range(len(files))))
    if cache:
        np.save(cache, vol)
    return vol


# ---- transfer functions ---------------------------------------------------------------------------

def drp_tfs(p):
    """Labels: an opaque mineral map (pores pale, like a cross-section in the paper) and a faint version."""
    pore = (215, 225, 240)
    cols = [pore] + [c for _, c in p.classes[1:]]
    last = p.n_classes - 1
    eps = 0.004                                    # keeps neighbouring classes from smearing into each other
    keys = []
    for k in range(p.n_classes):
        lo = 0.0 if k == 0 else k - 0.5 + eps
        hi = float(last) if k == last else k + 0.5 - eps
        keys += [(lo, cols[k], 255), (hi, cols[k], 255)]
    faint = [(0.0, (0, 0, 0), 0), (0.5, (0, 0, 0), 0)]      # pores clear, minerals faint: the interior shows through
    for k in range(1, p.n_classes):
        c = p.classes[k][1]
        faint += [(k - 0.45, c, 0), (float(k), c, 14), (k + 0.45, c, 0)]
    faint.sort(key=lambda t: t[0])
    return {"map": keys, "translucent": faint}


GRAY_GAMMA = 1.5          # > 1 darkens the volume's grayscale tint


def gro_tfs(p):
    """Density: breakpoints in raw grey values (air and the ring artifacts below ~6000 are clear)."""
    raw = p.tf_raw
    plag, pyx, pyx_edge, dense = (100, 150, 230), (240, 165, 70), (225, 190, 130), (255, 250, 190)
    tfs = {
        "map": [(6000, (60, 90, 140), 0), (7500, (70, 105, 160), 255), (9000, plag, 255), (11000, (130, 165, 205), 255),
                (12500, pyx_edge, 255), (15700, pyx, 255), (17500, (245, 205, 110), 255), (18500, dense, 255),
                (22000, (255, 255, 255), 255)],
        # faint: the interior shows through, dense grains stand out
        "translucent": [(6000, plag, 0), (7500, plag, 3), (9000, plag, 4), (12500, pyx_edge, 3), (15700, pyx, 4),
                        (17500, pyx, 4), (18500, dense, 30), (22000, (255, 255, 255), 40)],
    }
    # grayscale like a CT slice: gray levels measured from a reference render (air 0, low phase ~49, mid ~95)
    gray = (0, 35, 49, 63, 73, 95, 130, 200, 255)
    # "_gray_plain" (leading underscore = not written as a tint) colours the slice images; the volume's tint is the
    # same levels pushed through a gamma curve, which makes it darker (GRAY_GAMMA 1 = identical to the slice planes)
    tfs["_gray_plain"] = [(v, (g, g, g), 0 if i == 0 else 255) for i, (v, g) in enumerate(zip(raw, gray))]
    dark = [round(255 * (g / 255) ** GRAY_GAMMA) for g in gray]
    tfs["gray"] = [(v, (g, g, g), 0 if i == 0 else 255) for i, (v, g) in enumerate(zip(raw, dark))]
    # natural colours, picked by eye from the photo-textured model: low = white, mid = brown, dense = pale gold
    nat = ((60, 55, 50), (150, 145, 138), (225, 222, 214), (205, 195, 175), (180, 155, 115), (140, 110, 70),
           (120, 95, 60), (240, 205, 110), (255, 245, 200))
    tfs["natural"] = [(v, c, 0 if i == 0 else 255) for i, (v, c) in enumerate(zip(raw, nat))]
    return tfs


PRESETS = {p.key: p for p in [
    Preset(
        key="drp523", ident="DRP523", title="DRP-523", kind="labels",
        subject="North Sea sandstone micro-CT, multimineral segmentation",
        credit=["Data: Digital Rocks Portal DRP-523 'Multimineral Model' (Armstrong, Mostaghimi, McClure; UNSW),",
                "doi 10.17612/NXDJ-0Y17, license ODC-BY 1.0."],
        voxel_mm=0.00232072,                  # from the netCDF header (voxel_size_xyz, mm)
        scale=1e5,                            # 1 mm of rock -> 100 m in the scene
        # Names/colours follow the legend of Fig. 3b in the paper (Elsevier pii S0920410518304947), linked from the
        # DRP-523 record. ASSUMPTION: the legend order matches the label values 0..8 (consistent with the
        # abundances: label 2 = 42% = quartz+plagioclase; labels 6-8 are ~0.05% each). Not verified.
        classes=[("Pore", (0, 0, 0)), ("Kaolinite", (60, 140, 60)), ("Quartz+Plagioclase", (235, 225, 70)),
                 ("K-feldspar+Musc./Illite", (215, 140, 50)), ("Mix", (150, 150, 165)), ("Siderite", (90, 215, 235)),
                 ("Unclassified", (105, 105, 120)), ("Pyrite", (230, 50, 210)),
                 ("Zircon", (245, 245, 245))],   # black in the paper; white here so it shows on a black sky
        vmin=0, vmax=8, vis_unit="class", reduce="stride", interface="void",
        default_tiers=[4], default_points=8_000_000, balance="proportional",
        point_style=dict(opacity="0.5", maxsize="0.1", additive=False, size=1.0),
        start_cut=0, dtype=np.uint8, loader=load_netcdf_blocks,
        plane_tf="map", tf_builder=drp_tfs,
        tf_actions=[("TintMap", "Tint: opaque mineral map", "transfer"),
                    ("TintFaint", "Tint: translucent (see inside)", "translucent")],
        description="Mineral classes, 1000^3 voxels at 2.32 um. Opaque map: pores pale, minerals coloured as in the "
                    "paper's Fig. 3b.",
    ),
    Preset(
        key="gro17049", ident="GRO17049", title="GRO 17049,8", kind="density",
        subject="Antarctic meteorite GRO 17049,8 (polymict eucrite), X-ray CT",
        credit=["Data: NASA Astromaterials 3D (Acquisition & Curation Office, JSC); scan by M. Colbert, UT High-Resolution",
                "X-ray CT Facility, 2019-09-12."],
        voxel_mm=0.0172,                      # 17.2 um (scan parameters PDF)
        scale=1e4,                            # 1 mm of rock -> 10 m in the scene
        # density bands, NOT confirmed mineral identifications
        classes=[("Void", (0, 0, 0)), ("Low density (plagioclase-like)", (100, 150, 230)),
                 ("Mid density (pyroxene-like)", (240, 165, 70)), ("High density (metal/sulfide/oxide)", (255, 250, 150))],
        vmin=1500, vmax=22000, vis_unit="xct", reduce="mean", interface="other class",
        default_tiers=[4], default_points=9_000_000, balance="even",
        # additive blending: points add up into a density glow and never hide each other (no depth writes)
        point_style=dict(opacity="(k == 3) and 0.02 or 0.006", maxsize="0.1", additive=True,
                         size=1.0),
        start_cut=80, dtype=np.uint16, loader=load_tiff_stack,
        thresholds=(6500, 12000, 18000), open_class=1,
        tf_raw=(6000, 7500, 9000, 11000, 12500, 15700, 17500, 18500, 22000),
        plane_tf="_gray_plain", tf_builder=gro_tfs, default_tf="gray",
        tf_actions=[("TintMap", "Tint: opaque density map", "transfer"),
                    ("TintGray", "Tint: grayscale (CT-slice look)", "gray"),
                    ("TintNatural", "Tint: natural colours", "natural"),
                    ("TintFaint", "Tint: translucent (see inside)", "translucent")],
        description="Grayscale density: low = plagioclase-like, mid = pyroxene-like, bright = dense phases.",
    ),
]}


# -------------------------------------------------------------------------------------------------
# Data: transfer functions, volume tiers, class map, points, slice images
# -------------------------------------------------------------------------------------------------

def tf_file_name(name):
    return "transfer.txt" if name in ("map", "transfer") else "tf_%s.txt" % name


def write_tf(path, keys, p):
    """keys: [(raw value, (r,g,b), alpha 0..255)]. width = size of the colour lookup table (OpenSpace default 512);
    it must be large or the narrow steps get smeared."""
    with open(path, "w") as f:
        f.write("width 1024\nlower 0.0\nupper 1.0\n\n")
        for v, c, al in keys:
            f.write("mappingkey %.5f %d %d %d %d\n" % ((v - p.vmin) / (p.vmax - p.vmin), *c, al))


def write_tfs(p, d, skip=()):
    for name, keys in p.tf_builder(p).items():
        if name.startswith("_") or (name in skip):
            continue
        write_tf(os.path.join(d, tf_file_name(name)), keys, p)


def write_volume(p, vol, step, out, subdir):
    """Volume at 1/step resolution per axis. 'mean' presets average each step^3 block (a plain stride would alias
    thin features such as cracks); 'stride' presets (class ids) subsample. Edge voxels that do not fill a whole
    block are dropped."""
    d = os.path.join(out, subdir)
    os.makedirs(d, exist_ok=True)
    nz, ny, nx = (s_ // step for s_ in vol.shape)
    # x is the fastest axis of vol[z, y, x] => already the order RawVolumeReader expects
    with open(os.path.join(d, p.lower + ".rawvolume"), "wb") as f:
        for z0 in range(0, nz * step, 64 * step):
            z1 = min(nz * step, z0 + 64 * step)
            if p.reduce == "mean" and step > 1:
                c = np.asarray(vol[z0:z1, :ny * step, :nx * step])
                c = c.reshape((z1 - z0) // step, step, ny, step, nx, step).mean(axis=(1, 3, 5), dtype=np.float32)
            else:
                c = np.asarray(vol[z0:z1:step, :ny * step:step, :nx * step:step])
            np.clip(c, p.vmin, p.vmax).astype(np.float32).tofile(f)
    size = [n * step * p.voxel_mm * 1e-3 * p.scale for n in (nx, ny, nz)]
    with open(os.path.join(d, p.lower + ".dictionary"), "w") as f:
        f.write("return {Dimensions={%d,%d,%d},LowerDomainBound={0,0,0},UpperDomainBound={%.9g,%.9g,%.9g},"
                'MinValue=%g,MaxValue=%g,Time="2026-01-01T00:00:00.000",VisUnit="%s"}\n'
                % (nx, ny, nz, *size, p.vmin, p.vmax, p.vis_unit))
    write_tfs(p, d)
    print("volume %s" % subdir, (nz, ny, nx), "size_m", size, flush=True)
    return size


def classify(p, a):
    """Density class per voxel: 0 void, then one more per threshold."""
    c = np.zeros(a.shape, np.uint8)
    for t in p.thresholds:
        c += a >= t
    return c


def class_map(p, vol, chunk=96):
    """Class id per voxel. Labels are their own class map. Density: thresholds, then the open_class band is opened
    (removes 1-voxel shells): partial-volume voxels at the rock surface and along cracks fall in the low-density
    range and would otherwise paint a false low-density skin."""
    if p.kind == "labels":
        return vol
    from scipy import ndimage
    nz = vol.shape[0]
    cm = np.zeros(vol.shape, np.uint8)
    st = ndimage.generate_binary_structure(3, 1)
    halo = 2
    for z0 in range(0, nz, chunk):
        lo, hi = max(0, z0 - halo), min(nz, z0 + chunk + halo)
        c = classify(p, np.asarray(vol[lo:hi]))
        low = ndimage.binary_opening(c == p.open_class, structure=st)
        c[(c == p.open_class) & ~low] = 0
        cm[z0:min(nz, z0 + chunk)] = c[z0 - lo:z0 - lo + min(chunk, nz - z0)]
        print("  classify %d/%d" % (min(nz, z0 + chunk), nz), flush=True)
    return cm


def interface(p, cm, z0, z1):
    """Boolean mask over slices [z0, z1) of solid voxels with a 6-neighbour that is void (labels) or of another class
    (density), and the class values of those slices. A 1-slice halo is read on each side so chunk borders are exact."""
    lo, hi = max(0, z0 - 1), min(cm.shape[0], z1 + 1)
    c = np.asarray(cm[lo:hi])
    solid_only = p.interface == "void"
    diff = np.zeros(c.shape, bool)
    for ax in range(3):
        a = np.moveaxis(c, ax, 0)
        dd = np.moveaxis(diff, ax, 0)
        ne = (a[1:] > 0) != (a[:-1] > 0) if solid_only else a[1:] != a[:-1]
        dd[1:] |= ne
        dd[:-1] |= ne
    o, n = z0 - lo, z1 - z0
    mid = c[o:o + n]
    return (mid > 0) & diff[o:o + n], mid


def write_points(p, vol, max_points, out, scale, chunk=96, seed=0):
    d = os.path.join(out, "points")
    os.makedirs(d, exist_ok=True)
    nc = p.n_classes
    if p.kind == "density":
        print("classifying ...", flush=True)
    cm = class_map(p, vol)
    nz = cm.shape[0]
    total = np.zeros(nc, np.int64)
    for z0 in range(0, nz, chunk):
        f, mid = interface(p, cm, z0, min(nz, z0 + chunk))
        total += np.bincount(mid[f], minlength=nc)
    print("interface voxels per class", total[1:].tolist(), flush=True)
    if p.balance == "even":
        cap = max_points // (nc - 1)
        keep_p = np.minimum(1.0, cap / np.maximum(total, 1))      # rare classes are kept whole
    else:
        keep_p = np.full(nc, min(1.0, max_points / max(1, int(total.sum()))))
    vox_m = p.voxel_mm * 1e-3 * scale
    suffix = "_j%dk" % (max_points // 1000)
    files = {}
    for k in range(1, nc):
        files[k] = open(os.path.join(d, "class%d%s.csv" % (k, suffix)), "w")
        files[k].write("x,y,z\n")
    rng = np.random.default_rng(seed)
    counts = {k: 0 for k in range(1, nc)}
    for z0 in range(0, nz, chunk):
        f, mid = interface(p, cm, z0, min(nz, z0 + chunk))
        zi, yi, xi = np.nonzero(f)
        lab = mid[zi, yi, xi]
        keep = rng.random(len(zi)) < keep_p[lab]
        zi, yi, xi, lab = zi[keep] + z0, yi[keep], xi[keep], lab[keep]
        for k in range(1, nc):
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


def slice_luts(p, nvalues):
    """colour and alpha lookup tables (raw value -> RGB, alpha) for the slice images, from the preset's plane transfer
    function; alpha comes from the opaque map so air stays transparent."""
    tfs = p.tf_builder(p)
    colour = tfs[p.plane_tf]
    amap = tfs["map"]
    x = np.arange(nvalues)
    rgb = np.stack([np.interp(x, [k[0] for k in colour], [k[1][i] for k in colour]) for i in range(3)], -1)
    al = np.interp(x, [k[0] for k in amap], [k[2] for k in amap])
    return rgb.round().astype(np.uint8), al.round().astype(np.uint8)


def write_stack(p, vol, out, flip=True):
    """Full-resolution slice images along all three axes, RGBA PNG (air transparent):
      stack/   z%04d.png  (rows = y,  cols = x)    planes of constant z
      stack_x/ x%04d.png  (rows = z,  cols = y)    planes of constant x
      stack_y/ y%04d.png  (rows = z,  cols = x)    planes of constant y
    flip: texture row 0 is drawn at the top (+y / +z) while the volume's row/z index 0 is at the low end."""
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image
    rgb, al = slice_luts(p, 65536 if vol.dtype == np.uint16 else 256)
    nz, ny, nx = vol.shape
    vol = np.array(vol)      # into RAM: the x/y slices are strided reads

    def save(a, path):
        if flip:
            a = a[::-1]
        Image.fromarray(np.concatenate([rgb[a], al[a][..., None]], -1), "RGBA").save(path, compress_level=3)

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


# -------------------------------------------------------------------------------------------------
# Asset templates. @TOKENS@ are filled by fill(); the Lua is the same for every dataset.
# -------------------------------------------------------------------------------------------------

ASSET_CENTER = r"""-- @SUBJECT@: a fixed focus point at the exact centre of the CT block (generated)
-- Required by the points, volume and slice-plane assets, so whichever of them is loaded has a stable camera target
-- (the slice planes themselves move, so they make poor focus nodes).
local sun = asset.require("scene/solarsystem/sun/transforms")   -- defines SolarSystemBarycenter

-- Everything else of this dataset is a child of this node. It sits in the asteroid belt, about Vesta's
-- distance from the solar system barycentre (2.36 AU), with a fixed offset.
local node = {
  Identifier = "@ID@Center",
  Parent = "SolarSystemBarycenter",
  Transform = { Translation = { Type = "StaticTranslation", Position = { 3.53e11, 0.0, 0.0 } } },
  BoundingSphere = @BS@,
  InteractionSphere = 2,
  GUI = {
    Name = "@TITLE@ (centre of the block)",
    Path = "/Micro-CT",
    Description = "Focus point at the centre of the @TITLE@ CT block (@MM@ mm, shown at @MPERMM@ m per mm)."
  }
}

local actions = {
  { "Focus", "Focus: centre of the block", "openspace.navigation.setFocus('@ID@Center')" },
  { "FlyTo", "Fly to: centre of the block", "openspace.navigation.flyTo('@ID@Center', 2.0)" }
}

asset.onInitialize(function()
  openspace.addSceneGraphNode(node)
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "@AP@.center." .. a[1], Name = a[2], Command = a[3],
      GuiPath = "/@TITLE@", IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("@AP@.center." .. a[1]) end
  openspace.removeSceneGraphNode(node.Identifier)
end)
"""

ASSET_VOL = r"""-- @SUBJECT@: volume (generated)
@CREDIT@
asset.require("./@AP@_center")
local node = {
  Identifier = "@ID@Volume",
  Parent = "@ID@Center",
  BoundingSphere = @BS@,
  InteractionSphere = @BS@,
  Transform = { Translation = { Type = "StaticTranslation", Position = { -@HX@, -@HY@, -@HZ@ } } },
  Renderable = {
    Type = "RenderableTimeVaryingVolume",
    SourceDirectory = asset.resource("@VOLDIR@"),
    TransferFunction = asset.resource("@VOLDIR@/@DEFTF@"),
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
    Name = "@TITLE@ (Volume@TIERNAME@)",
    Path = "/Micro-CT",
    Description = "@SUBJECT@, @DIMS@ voxels at @VOXUM@ um (@MM@ mm). @DESC@"
  }
}

-- Slab actions need the CartesianLowerBound/CartesianUpperBound properties of the volume module, which
-- releases up to v0.22.1 lack: they are registered only when the property exists (checked once the node is added).
-- Stateless: the active axis is the one whose [lower, upper] range is narrowest; its centre and
-- thickness are read back from the properties (fractions of the block side).
local function fwd(p) return (tostring(p):gsub("\\", "/")) end
local TF = {
@TFPATHS@}
local R = "Scene.@ID@Volume.Renderable."

local PRE = [[
local P = "Scene.@ID@Volume.Renderable."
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
    Anchor = "@ID@Volume", Position = pos, ReferenceFrame = "Root", Up = up
  })
end
-- Box ("chunk") of the volume around the camera. The node is centred on the origin, so with the camera
-- anchored on a @TITLE@ node its position relative to the anchor maps to fractions of each side.
local HALF = { @HX@, @HY@, @HZ@ }
local function chunk(w)
  local s = openspace.navigation.getNavigationState("Root")
  if not string.find(s.Anchor, "^@ID@") then
    openspace.printWarning("@TITLE@ chunk: focus a @TITLE@ node first (anchor is " .. s.Anchor .. ")")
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

local function setTf(name)
  return "openspace.setPropertyValueSingle('" .. R .. "TransferFunctionPath', '" .. TF[name] .. "')"
end

local slabActions = {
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
}

local actions = {
  { "ViewX", "View: along X", "view({ @VIEW@, 0, 0 }, { 0, 0, 1 })" },
  { "ViewY", "View: along Y", "view({ 0, @VIEW@, 0 }, { 0, 0, 1 })" },
  { "ViewZ", "View: along Z", "view({ 0, 0, @VIEW@ }, { 0, 1, 0 })" },
@TINTS@}

local function register(list, path)
  for _, a in ipairs(list) do
    openspace.action.registerAction({
      Identifier = "@AP@.volume." .. a[1], Name = a[2],
      Command = (a[4] and "" or PRE) .. a[3],
      GuiPath = path, IsLocal = true
    })
  end
end
local function unregister(list)
  for _, a in ipairs(list) do openspace.action.removeAction("@AP@.volume." .. a[1]) end
end

local hasSlab = false
asset.onInitialize(function()
  openspace.addSceneGraphNode(node)
  hasSlab = openspace.hasProperty(R .. "CartesianLowerBound")
  register(actions, "/@TITLE@/Volume")
  if hasSlab then
    register(slabActions, "/@TITLE@/Volume")
@STARTCUT@  else
    openspace.printInfo("@TITLE@: this OpenSpace has no volume Cartesian bounds; slice and chunk actions are not available")
  end
end)
asset.onDeinitialize(function()
  unregister(actions)
  if hasSlab then unregister(slabActions) end
  openspace.removeSceneGraphNode(node.Identifier)
end)
"""

STARTCUT = r"""    -- Start as a cube cut from the middle (side = @SIDE@ scene units) so enabling the volume is cheap;
    -- the Slice off action restores the full block.
    local H, side = { @HX@, @HY@, @HZ@ }, @SIDE@
    local lo, hi = {}, {}
    for i = 1, 3 do
      local h = side / (4 * H[i])
      lo[i], hi[i] = 0.5 - h, 0.5 + h
    end
    openspace.setPropertyValueSingle("Scene.@ID@Volume.Renderable.CartesianLowerBound", lo)
    openspace.setPropertyValueSingle("Scene.@ID@Volume.Renderable.CartesianUpperBound", hi)
"""

ASSET_PTS = r"""-- @SUBJECT@: point cloud of class boundaries (generated)
@CREDIT@
asset.require("./@AP@_center")
local colors = {
@COLORS@}
local names = { @NAMES@ }
local nodes = {}
for k, c in ipairs(colors) do
  table.insert(nodes, {
    Identifier = "@ID@Points" .. k,
    Parent = "@ID@Center",
    BoundingSphere = @BS@,
    InteractionSphere = @BS@,
    Transform = { Translation = { Type = "StaticTranslation", Position = { -@HX@, -@HY@, -@HZ@ } } },
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource("points/class" .. k .. "@SUFFIX@.csv"),
      Unit = "m",
      Opacity = @OPACITY@,
      Coloring = { FixedColor = c, EnableOutline = false },
      UseAdditiveBlending = @ADDITIVE@,
      SizeSettings = { ScaleFactor = @SF@, EnableMaxSizeControl = true, MaxSize = @MAXSIZE@ }
    },
    GUI = {
      Name = "@TITLE@ Points: " .. names[k],
      Path = "/Micro-CT/@TITLE@ Points"
    }
  })
end

-- Actions ---------------------------------------------------------------------------------------
local PR = "Scene.@ID@Points1.Renderable."
local ALL = "Scene.@ID@Points*.Renderable."
local actions = {
  { "SizeUp", "Points: larger (max size)",
    "local v = openspace.propertyValue('" .. PR .. "Sizing.MaxSize') " ..
    "openspace.setPropertyValue('" .. ALL .. "Sizing.MaxSize', math.min(20, v * 1.5))" },
  { "SizeDown", "Points: smaller (max size)",
    "local v = openspace.propertyValue('" .. PR .. "Sizing.MaxSize') " ..
    "openspace.setPropertyValue('" .. ALL .. "Sizing.MaxSize', math.max(0.05, v / 1.5))" },
  { "ShowAll", "Points: show all classes",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', true)" },
  { "HideAll", "Points: hide all", "openspace.setPropertyValue('" .. ALL .. "Enabled', false)" },
  -- switch between representations (a hidden/missing node is simply skipped)
  { "ShowPoints", "Show: points only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', true) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.@ID@Volume.Renderable.Enabled', false)" },
  { "ShowVolume", "Show: volume only",
    "openspace.setPropertyValue('" .. ALL .. "Enabled', false) " ..
    "pcall(openspace.setPropertyValueSingle, 'Scene.@ID@Volume.Renderable.Enabled', true)" },
  { "View", "Points: overview camera",
    "openspace.navigation.setNavigationState({ Anchor = '@ID@Points1', " ..
    "Position = { @PV@, @PV@, @PV@ }, ReferenceFrame = 'Root', Up = { 0, 0, 1 } })" }
}
for k = 1, #names do
  local p = "Scene.@ID@Points" .. k .. ".Renderable.Enabled"
  table.insert(actions, {
    "Toggle" .. k, "Points: toggle " .. names[k],
    "local p = '" .. p .. "' openspace.setPropertyValueSingle(p, not openspace.propertyValue(p))"
  })
end

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "@AP@.points." .. a[1], Name = a[2], Command = a[3],
      GuiPath = "/@TITLE@/Points", IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("@AP@.points." .. a[1]) end
  for _, n in ipairs(nodes) do openspace.removeSceneGraphNode(n.Identifier) end
end)
"""

ASSET_PLANES = r"""-- @SUBJECT@: full-resolution CT slice planes (generated)
-- Three planes (x, y, z) that move through the block; an action swaps the texture to the slice at the new position.
@CREDIT@
asset.require("./@AP@_center")
local function fwd(p) return (tostring(p):gsub("\\", "/")) end
local DIR = { x = fwd(asset.resource("stack_x")), y = fwd(asset.resource("stack_y")), z = fwd(asset.resource("stack")) }
local HX, HY, HZ = @HX@, @HY@, @HZ@

local function plane(axis, size, rotation, first)
  return {
    Identifier = "@ID@Plane" .. string.upper(axis),
    Parent = "@ID@Center",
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
    GUI = { Name = "@TITLE@ slice plane " .. string.upper(axis), Path = "/Micro-CT/@TITLE@ Slice Planes" }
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
local function node(a) return "Scene.@ID@Plane" .. string.upper(a) end
-- OpenSpace's Lua forbids reading or creating undeclared globals, so the per-axis state is one table kept in _G
-- through rawget/rawset (which bypass that check); it survives between actions.
local function state()
  local S = rawget(_G, "@ID@_STATE")
  if not S then S = { I = {}, AX = nil } rawset(_G, "@ID@_STATE", S) end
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
  local P = "Scene.@ID@Volume.Renderable."
  if not openspace.hasProperty(P .. "CartesianLowerBound") then
    error("this OpenSpace version has no volume Cartesian bounds (needs a newer release)")
  end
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
    "if not string.find(s.Anchor, '^@ID@') then " ..
    "openspace.printWarning('@TITLE@ planes: focus a @TITLE@ node first (anchor is ' .. s.Anchor .. ')') return end " ..
    "show('" .. a .. "', (s.Position[IDX['" .. a .. "']] + H['" .. a .. "']) / VOX + 0.5)" })
  table.insert(actions, { A .. "Off", "Plane " .. A .. ": hide",
    "openspace.setPropertyValueSingle(node('" .. a .. "') .. '.Renderable.Enabled', false)" })
end
-- Links to the volume's slab cut. These need the volume's CartesianLowerBound/UpperBound properties, which
-- releases up to v0.22.1 lack; they are registered unless the volume node exists without them (if the volume
-- is loaded later the actions are registered and warn when used on an OpenSpace without the properties).
local cutActions = {}
table.insert(cutActions, { "MatchCut", "Planes: slice at volume cut",
  "local a, c, w = narrow() " ..
  "if w > 0.999 then openspace.printWarning('@TITLE@ planes: the volume has no cut (use Slice: along X/Y/Z first)') return end " ..
  "show(a, c * N[a] + 0.5)" })
table.insert(cutActions, { "CutHere", "Volume: cut at the current plane",
  "if not openspace.hasProperty('Scene.@ID@Volume.Renderable.CartesianLowerBound') then " ..
  "openspace.printWarning('@TITLE@ planes: this OpenSpace has no volume Cartesian bounds') return end " ..
  "local a = state().AX or 'z' local c, h = (cur(a) - 0.5) / N[a], 0.01 " ..
  "local lo, hi = { 0, 0, 0 }, { 1, 1, 1 } lo[IDX[a]], hi[IDX[a]] = math.max(0, c - h), math.min(1, c + h) " ..
  "local P = 'Scene.@ID@Volume.Renderable.' " ..
  "openspace.setPropertyValueSingle(P .. 'CartesianLowerBound', lo) " ..
  "openspace.setPropertyValueSingle(P .. 'CartesianUpperBound', hi) " ..
  "openspace.setPropertyValueSingle(P .. 'Enabled', true)" })
table.insert(actions, { "ShowAll", "Planes: show all three (current slices)",
  "for _, a in ipairs({ 'x', 'y', 'z' }) do show(a, cur(a)) end" })
table.insert(actions, { "AllOff", "Planes: hide all",
  "for _, a in ipairs({ 'x', 'y', 'z' }) do openspace.setPropertyValueSingle(node(a) .. '.Renderable.Enabled', false) end" })
table.insert(actions, { "Only", "Show: planes only (hide points and volume)",
  "pcall(openspace.setPropertyValue, 'Scene.@ID@Points*.Renderable.Enabled', false) " ..
  "pcall(openspace.setPropertyValueSingle, 'Scene.@ID@Volume.Renderable.Enabled', false) " ..
  "show(state().AX or 'z', cur(state().AX or 'z'))" })

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  local P = "Scene.@ID@Volume.Renderable."
  if openspace.hasProperty(P .. "CartesianLowerBound") or not openspace.hasProperty(P .. "Enabled") then
    for _, a in ipairs(cutActions) do table.insert(actions, a) end
  end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "@AP@.planes." .. a[1], Name = a[2], Command = PRE .. a[3],
      GuiPath = "/@TITLE@/Slice planes", IsLocal = true,
      Color = COLORS[string.lower(string.sub(a[1], 1, 1))]
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("@AP@.planes." .. a[1]) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
  rawset(_G, "@ID@_STATE", nil)
end)
"""


ASSET_META = r"""-- @SUBJECT@: everything in one asset (generated)
-- Requires the centre node, the volume (one resolution tier), the point clouds and, when they were built, the slice
-- planes, so a profile only has to include this file. Actions are under "/@TITLE@" in the actions panel.
@CREDIT@
@REQUIRES@"""


ASSET_AXES = r"""-- @SUBJECT@: size reference (generated)
-- A wireframe of the whole block, a coloured scale bar along each edge from the corner (X red, Y green, Z blue,
-- @BAR@ long) and text labels: the bar length at each bar tip and the full block size at the far end of each edge.
-- Toggle all of it with the "Axes: show / hide" action.
asset.require("./@AP@_center")
local nodes = {
  {
    Identifier = "@ID@AxesBox",
    Parent = "@ID@Center",
    Transform = { Scale = { Type = "StaticScale", Scale = @LONGEST@ } },
    Renderable = {
      Type = "RenderableBoxGrid",
      Size = { @BOXSIZE@ },                       -- fractions of the scale above: the block extent in scene metres
      Color = { 0.75, 0.75, 0.75 },
      LineWidth = 1.0
    },
    GUI = { Name = "@TITLE@ block outline", Path = "/Micro-CT/@TITLE@ Axes" }
  },
  {
    Identifier = "@ID@Axes",
    Parent = "@ID@Center",
    Transform = {
      Translation = { Type = "StaticTranslation", Position = { -@HX@, -@HY@, -@HZ@ } },
      Scale = { Type = "StaticScale", Scale = @BARLEN@ }     -- the axes are 1 unit long: scale = the scale bar
    },
    Renderable = {
      Type = "RenderableCartesianAxes",
      XColor = { 0.85, 0.25, 0.25 }, YColor = { 0.25, 0.75, 0.30 }, ZColor = { 0.35, 0.50, 0.95 }
    },
    GUI = { Name = "@TITLE@ scale axes (@BAR@)", Path = "/Micro-CT/@TITLE@ Axes" }
  },
  {
    Identifier = "@ID@AxesLabels",
    Parent = "@ID@Center",
    Transform = { Translation = { Type = "StaticTranslation", Position = { -@HX@, -@HY@, -@HZ@ } } },
    Renderable = {
      Type = "RenderablePointCloud",
      File = asset.resource("@AP@_axes_labels.csv"),
      Unit = "m",
      Coloring = { FixedColor = { 1.0, 1.0, 1.0 }, EnableOutline = false },
      SizeSettings = { ScaleFactor = @DOT@, EnableMaxSizeControl = true, MaxSize = 0.3 },
      DataMapping = { Name = "name" },
      -- Size is an exponent: the text is 10^Size scene metres tall (about 1/25 of the block)
      Labels = { Enabled = true, Size = @LSIZE@, MinMaxSize = { 1, 30 } }
    },
    GUI = { Name = "@TITLE@ size labels", Path = "/Micro-CT/@TITLE@ Axes" }
  }
}

local actions = {
  { "Toggle", "Axes: show / hide",
    "local p = 'Scene.@ID@Axes.Renderable.Enabled' local v = not openspace.propertyValue(p) " ..
    "openspace.setPropertyValue('Scene.@ID@Axes*.Renderable.Enabled', v)" },
  { "Show", "Axes: show", "openspace.setPropertyValue('Scene.@ID@Axes*.Renderable.Enabled', true)" },
  { "Hide", "Axes: hide", "openspace.setPropertyValue('Scene.@ID@Axes*.Renderable.Enabled', false)" },
  { "LabelsBigger", "Axes: larger labels",
    "local p = 'Scene.@ID@AxesLabels.Renderable.Labels.Size' " ..
    "openspace.setPropertyValueSingle(p, math.min(24, openspace.propertyValue(p) + 0.15))" },
  { "LabelsSmaller", "Axes: smaller labels",
    "local p = 'Scene.@ID@AxesLabels.Renderable.Labels.Size' " ..
    "openspace.setPropertyValueSingle(p, math.max(0.5, openspace.propertyValue(p) - 0.15))" }
}

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "@AP@.axes." .. a[1], Name = a[2], Command = a[3],
      GuiPath = "/@TITLE@/Axes", IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("@AP@.axes." .. a[1]) end
  for i = #nodes, 1, -1 do openspace.removeSceneGraphNode(nodes[i].Identifier) end
end)
"""


def nice_length_mm(longest_mm):
    """A 1/2/5 x 10^n mm scale-bar length of about a third of the block."""
    t = longest_mm / 3
    e = 10 ** math.floor(math.log10(t))
    return next(m * e for m in (5, 2, 1) if m * e <= t)


def fmt_mm(mm):
    return ("%g um" % round(mm * 1e3, 3)) if mm < 1 else ("%.3g mm" % mm)


def write_axes(p, size, out):
    """axes_labels.csv (label positions, scene metres from the block corner) and the axes asset text."""
    bar_mm = nice_length_mm(max(size) / p.scale * 1e3)
    bar = bar_mm * 1e-3 * p.scale
    rows = []
    for i, ax in enumerate("XYZ"):
        tip = [0.0, 0.0, 0.0]
        tip[i] = bar
        rows.append((*tip, "%s %s" % (ax, fmt_mm(bar_mm))))
        far = [0.0, 0.0, 0.0]
        far[i] = size[i]
        rows.append((*far, "%s %s" % (ax, fmt_mm(size[i] / p.scale * 1e3))))
    with open(os.path.join(out, p.lower + "_axes_labels.csv"), "w", newline="") as f:
        f.write("x,y,z,name\n")
        for r in rows:
            f.write("%.9g,%.9g,%.9g,%s\n" % r)
    longest = max(size)
    return fill(p, ASSET_AXES, size, BAR=fmt_mm(bar_mm), BARLEN="%.9g" % bar, LONGEST="%.9g" % longest,
                LSIZE="%.2f" % math.log10(longest / 25), BOXSIZE=", ".join("%.9g" % (s_ / longest) for s_ in size), DOT="%.9g" % (p.voxel_mm * 1e-3 * p.scale * 0.5))


def fill(p, text, size, **kw):
    """Replace @TOKENS@: the preset's names plus the block geometry (size = block extent in scene metres)."""
    sx, sy, sz = size
    longest = max(size)
    mm = tuple(s_ / p.scale * 1e3 for s_ in size)
    kw.update(
        ID=p.ident, AP=p.lower, TITLE=p.title, SUBJECT=p.subject, DESC=p.description,
        CREDIT="\n".join("-- " + c for c in p.credit),
        VOXUM="%g" % (p.voxel_mm * 1e3), MPERMM="%g" % (p.scale * 1e-3),
        MM=" x ".join("%.1f" % m for m in mm),
        BS="%.9g" % (0.75 * longest), HX="%.9g" % (sx / 2), HY="%.9g" % (sy / 2), HZ="%.9g" % (sz / 2),
        VIEW="%.0f" % (1.8 * longest), PV="%.0f" % (1.4 * longest))
    for k, v in kw.items():
        text = text.replace("@%s@" % k, str(v))
    left = re.findall(r"@[A-Z]+@", text)
    assert not left, left
    return text


def volume_asset(p, size, tier_dims, step, subdir):
    n = max(tier_dims)
    step_txt = "%.5f" % (1.0 / n)
    # a ray must be able to cross the block diagonal: sqrt(3) / StepSize samples (+5 %)
    maxsteps = int(3 ** 0.5 / float(step_txt) * 1.05) + 1
    tfs = {k: v for k, v in p.tf_builder(p).items() if not k.startswith("_")}
    paths = "".join('  %s = fwd(asset.resource("%s/%s")),\n' % (n_, subdir, tf_file_name(n_))
                    for n_ in ["transfer"] + [k for k in tfs if k != "map"])
    tints = "".join('  { "%s", "%s", setTf("%s"), true },\n' % (aid, label, tf) for aid, label, tf in p.tf_actions)
    tints = tints.rstrip(",\n") + "\n"
    startcut = ""
    if p.start_cut:
        startcut = fill(p, STARTCUT, size, SIDE=p.start_cut)
    return fill(p, ASSET_VOL, size, STEP=step_txt, MAXSTEPS=maxsteps, VOLDIR=subdir,
                DIMS="%dx%dx%d" % tuple(tier_dims), TFPATHS=paths, DEFTF=tf_file_name(p.default_tf), TINTS=tints, STARTCUT=startcut,
                TIERNAME="" if step == 1 else ", 1/%d resolution" % step)


def points_asset(p, size, suffix, vox):
    cols = "".join("  { %.3f, %.3f, %.3f },\n" % tuple(c / 255 for c in p.classes[k][1]) for k in range(1, p.n_classes))
    nm = ", ".join('"%s"' % p.classes[k][0] for k in range(1, p.n_classes))
    st = p.point_style
    return fill(p, ASSET_PTS, size, COLORS=cols, NAMES=nm, SUFFIX=suffix, SF="%.9g" % st["size"],
                OPACITY=st["opacity"], MAXSIZE=st["maxsize"], ADDITIVE="true" if st["additive"] else "false")


# -------------------------------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("preset", choices=sorted(PRESETS))
    ap.add_argument("src", help="folder with the scan (drp523: block*.nc, gro17049: *.tif)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default=None, help="path of a cached .npy of the loaded volume (gro17049)")
    ap.add_argument("--vol-step", type=int, nargs="+", default=None,
                    help="volume tiers (only these are built; the meta asset requires the coarsest): 1 = full resolution (volume/), N = 1/N per axis (volume_stepN/ + "
                         "<p>_volume_stepN.asset). Default: the preset's")
    ap.add_argument("--skip-volume", action="store_true")
    ap.add_argument("--skip-points", action="store_true")
    ap.add_argument("--stack", action="store_true",
                    help="write the full-resolution slice images (x, y, z) and the slice-plane asset")
    ap.add_argument("--assets-only", action="store_true", help="only (re)write the .asset files, not the data")
    ap.add_argument("--no-flip", action="store_true", help="do not flip the slice images vertically")
    ap.add_argument("--max-points", type=int, default=None, help="total over all classes (default: the preset's)")
    ap.add_argument("--scale", type=float, default=None, help="scene metres per real metre (default: the preset's)")
    a = ap.parse_args()

    p = PRESETS[a.preset]
    if a.scale:
        p.scale = a.scale
    tiers = a.vol_step or p.default_tiers
    max_points = a.max_points or p.default_points
    os.makedirs(a.out, exist_ok=True)
    vol = p.loader(a.src, a.cache)
    nz, ny, nx = vol.shape
    vox = p.voxel_mm * 1e-3 * p.scale
    size = [n * vox for n in (nx, ny, nz)]
    do_data = not a.assets_only

    def put(name, text):
        with open(os.path.join(a.out, name), "w", newline="") as f:
            f.write(text)

    put(p.lower + "_center.asset", fill(p, ASSET_CENTER, size))
    for st in tiers:
        sub = "volume" if st == 1 else "volume_step%d" % st
        if do_data and not a.skip_volume:
            write_volume(p, vol, st, a.out, sub)
        elif a.assets_only and os.path.isdir(os.path.join(a.out, sub)):
            # refresh the tint variants of a tier already on disk; transfer.txt is left alone (it gets hand-edited)
            write_tfs(p, os.path.join(a.out, sub), skip=("map", "transfer"))
        dims = [s_ // st for s_ in (nx, ny, nz)]
        put(p.lower + ("_volume.asset" if st == 1 else "_volume_step%d.asset" % st),
            volume_asset(p, [k * st * vox for k in dims], dims, st, sub))
    if a.stack:
        write_stack(p, vol, a.out, flip=not a.no_flip)
    if a.stack or a.assets_only:
        put(p.lower + "_planes.asset", fill(p, ASSET_PLANES, size, NX=nx, NY=ny, NZ=nz, VOX="%.9g" % vox))
    put(p.lower + "_axes.asset", write_axes(p, size, a.out))
    suffix = "_j%dk" % (max_points // 1000)
    if do_data and not a.skip_points:
        write_points(p, vol, max_points, a.out, p.scale)
    if not a.skip_points:
        put(p.lower + "_points.asset", points_asset(p, size, suffix, vox))
    # the meta asset lists what is on disk (not just this run's flags): the coarsest volume tier, since they share a
    # node id, plus the points and slice planes if they have been built
    tier_of = {}
    for f in os.listdir(a.out):
        m = re.fullmatch(re.escape(p.lower) + r"_volume(?:_step(\d+))?\.asset", f)
        if m:
            tier_of[int(m.group(1) or 1)] = f[:-len(".asset")]
    reqs = [p.lower + "_center", p.lower + "_axes"]
    if tier_of:
        reqs.append(tier_of[max(tier_of)])
    reqs += [r for r in (p.lower + "_points", p.lower + "_planes") if os.path.exists(os.path.join(a.out, r + ".asset"))]
    put(p.lower + ".asset", fill(p, ASSET_META, size,
                                 REQUIRES="".join('asset.require("./%s")\n' % r for r in reqs)))


if __name__ == "__main__":
    main()
