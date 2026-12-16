# skyskan-conversion

## Which script to use

- `skyskan_convert.py`: the usual case, where each Display Target file holds one
  target per projector (planar viewports with a warp mesh).
- `skyskan_target_splitter.py`: splits files that hold several targets into one
  file per target, for use with `skyskan_convert.py`.
- `skyskan_fisheye_convert.py`: older setups where one projector is made of several
  cube-face targets (e.g. OSU: top + 4 sides, FOV 90). Writes one fisheye viewport
  per projector plus a merged OBJ mesh with fisheye UVs.
  `python skyskan_fisheye_convert.py <folder> --out <dir>`
  Use `--sgct-version 2` for nightlies; set front with `--front-azimuth` or
  `RenderEngine.GlobalRotation` (radians).
- `skyskan_fisheye_preview.py`: offline check of those meshes with a test pattern
  (needs numpy + matplotlib).
