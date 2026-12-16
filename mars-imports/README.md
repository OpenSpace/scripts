# mars-imports

These scripts build Mars datasets for OpenSpace that line up with each other in a single
reference frame.

| Stage | Folder | Status |
|---|---|---|
| HiRISE DTMs and orthos: per-DTM COGs, global DEM and ortho MRFs | [hirise/](hirise/) | inventory, stereo check done; prototype (phase 3) in progress |
| Rover trajectories from SPICE | — | planned |
| 3D tiles from rover navcam imagery | — | planned |
| Image planes on the surface with rover camera frustums | — | planned |

## Shared reference frame: [common/](common/)

- **Horizontal:** planetocentric latitude and east longitude on the IAU Mars 2000 sphere
  (3,396,190 m), with longitudes running −180..180. This is the CRS that ESRI's HiRISE Local
  Set and the OpenSpace Mars layers use (`common/crs.py`).
- **Grids:** the global equirectangular tiling (origin −180, 90; 512 px tiles; level z is
  640·2^z px wide). The HiRISE DEM tops out at level 15 and the ortho at level 17
  (`common/grid.py`).
- **Vertical:** every height product records its datum in its sidecar. The options are
  `areoid` (HiRISE DTMs), `sphere_3396190` (the OpenSpace globe) and `radius` (SPICE). Mixing
  datums without converting puts rovers kilometers off the terrain.
- **Truth:** source metadata (the PDS labels) defines where data sits. Comparisons with
  other products, such as ESRI's layer or neighboring DTMs, are measured and stored in
  sidecars, never baked into the data. That way a dataset can be re-pinned later from data
  alone.

`common/` uses only the Python standard library, so it imports on Windows, in WSL, and in
containers. Stage scripts add `mars-imports/` to `sys.path` and `import common`.
