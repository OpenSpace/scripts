"""Per-class density volumes for DRP-523 (one RenderableTimeVaryingVolume per mineral class).

Each class k becomes a float32 volume holding the fraction of voxels of class k in each
block (box filter, so boundaries are smooth and there is no false blending between classes),
with its own single-colour transfer function. Writes into --out:
  classvol/classK/{drp523_classK.rawvolume,.dictionary,transfer.txt,tf_slice.txt}  (K = 0..8; 0 = pore)
  drp523_classvolumes.asset   (nodes + slice actions using the Cartesian bounds)

transfer.txt is a low-alpha density cloud; tf_slice.txt is opaque (used by the slice actions).
OpenSpace reads these volumes as float32 only, so size per class = (1000/step)^3 * 4 bytes:
step 4 -> 250^3, 63 MB/class; step 2 -> 500^3, 500 MB/class (4.5 GB total); step 1 -> 4 GB/class.

Usage: python build_classvolumes.py <dir with block*.nc> --out <dir> [--step 4] [--scale 1e5]
"""
import argparse
import os

import numpy as np

import build_drp523 as b

# Note: this is a %-format template (classes, names, bounding sphere x2, step size), so a literal
# percent sign must be written %%.
ASSET = """-- DRP-523 multimineral sandstone, one density volume per class, with Cartesian-bound slice actions (generated)
local classes = { %s }
local names = { %s }
local nodes = {}
for _, k in ipairs(classes) do
  table.insert(nodes, {
    Identifier = "DRP523Class" .. k,
    Parent = "Root",
    BoundingSphere = %.9g,
    InteractionSphere = %.9g,
    Renderable = {
      Type = "RenderableTimeVaryingVolume",
      Enabled = (k ~= 0 and k ~= 2),  -- pore (0) and quartz (2, 42 percent of the rock) hide the rest; enable by hand
      SourceDirectory = asset.resource("classvol/class" .. k),
      TransferFunction = asset.resource("classvol/class" .. k .. "/transfer.txt"),
      StepSize = %.9g,
      Brightness = 1.0,
      SecondsBefore = 1e10,
      SecondsAfter = 1e10,
      GridType = "Cartesian"
    },
    GUI = {
      Name = "DRP-523 Volume: " .. names[k + 1],
      Path = "/Earth/Micro-CT/DRP-523 Class Volumes"
    }
  })
end

-- Slice actions --------------------------------------------------------------------------------
-- A slab is made with the volume's CartesianLowerBound / CartesianUpperBound (0..1 per axis; the same
-- sliders as in the GUI). Stateless: axis, centre c (0..1) and thickness t (fraction of the cube side)
-- are read back from the bounds of class 1; the axis is the one whose bounds are not 0..1.
local function q(p) return '"' .. (tostring(p):gsub("\\\\", "/")) .. '"' end
local sl, cl = {}, {}
for _, k in ipairs(classes) do
  sl[#sl + 1] = q(asset.resource("classvol/class" .. k .. "/tf_slice.txt"))
  cl[#cl + 1] = q(asset.resource("classvol/class" .. k .. "/transfer.txt"))
end
local PRE = "local SLICE = {" .. table.concat(sl, ",") .. "} local CLOUD = {" .. table.concat(cl, ",") .. "} " ..
[[
local B = "Scene.DRP523Class%%s.Renderable."
local function state()
  local lo = openspace.propertyValue(B:format("1") .. "CartesianLowerBound")
  local hi = openspace.propertyValue(B:format("1") .. "CartesianUpperBound")
  for a = 1, 3 do
    if lo[a] > 0.0005 or hi[a] < 0.9995 then return a, (lo[a] + hi[a]) / 2, hi[a] - lo[a] end
  end
  return nil, 0.5, 1.0
end
local function apply(axis, c, t, slice)
  for k = 0, 8 do
    local p = B:format(tostring(k))
    local lo, hi = { 0, 0, 0 }, { 1, 1, 1 }
    if axis then lo[axis] = math.max(0, c - t / 2); hi[axis] = math.min(1, c + t / 2) end
    openspace.setPropertyValueSingle(p .. "CartesianLowerBound", lo)
    openspace.setPropertyValueSingle(p .. "CartesianUpperBound", hi)
    openspace.setPropertyValueSingle(p .. "TransferFunctionPath", (slice and SLICE or CLOUD)[k + 1])
    if slice then
      openspace.setPropertyValueSingle(p .. "Enabled", k ~= 0)
    else
      openspace.setPropertyValueSingle(p .. "Enabled", k ~= 0 and k ~= 2)
    end
  end
end
]]

local actions = {
  { "SliceX", "Slice plane: along X", [[ local a, c, t = state(); apply(1, a and c or 0.5, a and t or 0.016, true) ]] },
  { "SliceY", "Slice plane: along Y", [[ local a, c, t = state(); apply(2, a and c or 0.5, a and t or 0.016, true) ]] },
  { "SliceZ", "Slice plane: along Z", [[ local a, c, t = state(); apply(3, a and c or 0.5, a and t or 0.016, true) ]] },
  { "SliceForward", "Slice plane: move forward", [[ local a, c, t = state(); if a then apply(a, math.min(1 - t / 2, c + 0.03), t, true) end ]] },
  { "SliceBack", "Slice plane: move back", [[ local a, c, t = state(); if a then apply(a, math.max(t / 2, c - 0.03), t, true) end ]] },
  { "SliceThicker", "Slice plane: thicker", [[ local a, c, t = state(); if a then apply(a, c, math.min(1, t * 1.5), true) end ]] },
  { "SliceThinner", "Slice plane: thinner", [[ local a, c, t = state(); if a then apply(a, c, math.max(0.004, t / 1.5), true) end ]] },
  { "SliceOff", "Slice plane: off (density clouds)", [[ apply(nil, 0.5, 1.0, false) ]] }
}

asset.onInitialize(function()
  for _, n in ipairs(nodes) do openspace.addSceneGraphNode(n) end
  for _, a in ipairs(actions) do
    openspace.action.registerAction({
      Identifier = "drp523." .. a[1],
      Name = a[2],
      Command = PRE .. a[3],
      GuiPath = "/DRP-523/Slices",
      IsLocal = true
    })
  end
end)
asset.onDeinitialize(function()
  for _, a in ipairs(actions) do openspace.action.removeAction("drp523." .. a[1]) end
  for _, n in ipairs(nodes) do openspace.removeSceneGraphNode(n.Identifier) end
end)
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--step", type=int, default=4, help="block size; 4 -> 250^3, 2 -> 500^3 per class")
    ap.add_argument("--scale", type=float, default=b.SCALE)
    ap.add_argument("--alpha", type=int, default=14, help="alpha (0-255) for a class as abundant as classes 1/3; rarer classes get more")
    a = ap.parse_args()
    b.SCALE = a.scale
    vol = b.load_volume(a.src)
    n = 1000 // a.step
    size_m = 1000 * b.VOXEL_MM * 1e-3 * b.SCALE
    cells = a.step ** 3
    ids = list(range(b.NLABELS))
    for k in ids:
        d = os.path.join(a.out, "classvol", "class%d" % k)
        os.makedirs(d, exist_ok=True)
        m = (vol == k).reshape(n, a.step, n, a.step, n, a.step)
        dens = (m.sum(axis=(1, 3, 5), dtype=np.uint32) / cells).astype(np.float32)
        dens.tofile(os.path.join(d, "drp523_class%d.rawvolume" % k))
        with open(os.path.join(d, "drp523_class%d.dictionary" % k), "w") as f:
            f.write(
                "return {Dimensions={%d,%d,%d},LowerDomainBound={0,0,0},"
                "UpperDomainBound={%.9g,%.9g,%.9g},MinValue=0,MaxValue=1,"
                'Time="2026-01-01T00:00:00.000",VisUnit="fraction"}\n'
                % (n, n, n, size_m, size_m, size_m)
            )
        c = (170, 190, 230) if k == 0 else b.COLORS[k]
        # density-cloud transfer function; alpha is per ray sample (not step-corrected), so it must be
        # small, and larger for rare classes so they stay visible. a.alpha is the class-1/3 value.
        mean = max(float(dens.mean()), 1e-4)
        amax = int(min(255, max(4, a.alpha * (0.14 / mean) ** 0.7))) if k else 6
        keys = [(0.0, 0), (0.1, 0), (0.5, max(1, amax * 3 // 7)), (1.0, amax)]
        for fname, kk in (("transfer.txt", keys),
                          # opaque map for slices: a block is "this mineral" above ~50% occupancy
                          ("tf_slice.txt", [(0.0, 0), (0.4, 0), (0.55, 255), (1.0, 255)])):
            with open(os.path.join(d, fname), "w") as f:
                f.write("width 1024\nlower 0.0\nupper 1.0\n\n")
                for p, al in kk:
                    f.write("mappingkey %.3f %d %d %d %d\n" % (p, *c, al))
        print("class", k, "mean density %.4f" % dens.mean(), "max %.2f" % dens.max())
    names = '"' + '", "'.join(b.NAMES) + '"'
    with open(os.path.join(a.out, "drp523_classvolumes.asset"), "w") as f:
        f.write(ASSET % (", ".join(map(str, ids)), names, size_m * 0.75, size_m * 0.75, 1.0 / n))
    print("done", n, "^3 per class, size_m", size_m)


if __name__ == "__main__":
    main()
