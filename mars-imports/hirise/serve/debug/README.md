# OpenSpace DEM wall debugging (2026-12-18)

Tools for the "DEM wall" investigation; see the hirise-phase3-status memory for findings.

- `probe.cpp` / `probe2.cpp`: built against OpenSpace's own GDAL 2.4.1
  (`C:/os/OpenSpace/modules/globebrowsing/ext/gdal`). `build.bat` / `build2.bat` (run from
  PowerShell: `cmd /c .\build.bat`). Run with `C:\OpenSpace\OpenSpace\bin` on PATH.
  - `probe.exe <wms|vrt> <lat> <lon0> <lon1> <overview|-1>`: read a row like OpenSpace does.
  - `probe2.exe <tile files...>`: decode raw tiles, count zeros / near-zero values.
- `emptyproxy.py`: local proxy on 127.0.0.1:8765 in front of wms.openspace.amnh.org; answers
  404 with `../empty_dem_512_f32.lrc` (emulates mod_mrf EmptyTile). `MIN_LEVEL` empties
  coarse levels too (test). `hirise_dem_proxy.wms` points a layer at it.
- Sample tiles: `esri_empty.lrc` (ESRI's 70-byte LERC1 empty tile), `e_0_0_1.lrc` (ESRI
  coarse tile), `c_0_0_1.lrc` (ours).

## Horizon "curtain" (confirmed 2026-12-18)

OpenSpace 0.22.1 marks an all-no-data height tile as a read Failure and never caches it, so
the chunk climbs to parent tiles, stopping at level 2. If every one of them is empty too,
it falls back to `DefaultTile`, which the shader reads as height 0 m. That draws whole
empty regions at the datum, a wall several km high. Proof: `INJECT_TILE=inject_dem_512_f32.lrc`
(made by `mkinject.py`: zeros plus a 16x16 block of -3000) makes `emptyproxy.py` put a few
valid pixels into the empty z<=7 tiles of one quadrant, and the curtain there disappears.
The full v1 mosaic touches every level-2/3 chunk, so it should not show this.
