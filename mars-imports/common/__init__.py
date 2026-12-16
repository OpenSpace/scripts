"""Shared Mars reference frame for the mars-imports stages.

Every stage (HiRISE, rover SPICE, navcam 3D tiles, image planes) uses these
definitions so their outputs line up with each other:

  crs     Mars 2000 sphere CRS and the vertical-datum vocabulary
  grid    the global equirectangular grids (ESRI-compatible tiling) and snapping
  hirise  rules for reading HiRISE PDS products correctly

Standard library only, so it imports both on Windows and inside WSL/containers.
Stage scripts add the mars-imports folder to sys.path and `import common`.
"""
