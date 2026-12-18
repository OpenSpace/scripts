# Credits: HiRISE global DEM and ortho mosaic (HiRISE-LS-V2, HiRISE-LS-DEM-V2)

Global Mars mosaics built by the American Museum of Natural History (AMNH) for OpenSpace, from
every public equatorial HiRISE digital terrain model (DTM) and its orthoimage. The data comes
from NASA's HiRISE team; AMNH reprojected and mosaicked it. Polar (stereographic) DTMs are
not in this version.

Suggested credit line for the layers:

> HiRISE DTMs and orthoimages: NASA/JPL/University of Arizona. Mosaic: AMNH / OpenSpace.

## Source data

- **HiRISE DTMs and orthoimages.** NASA Mars Reconnaissance Orbiter, HiRISE camera, operated
  by the University of Arizona. Products from the HiRISE DTM archive in the NASA Planetary Data
  System (PDS), <https://hirise-pds.lpl.arizona.edu/PDS/>; overview at
  <https://www.uahirise.org/dtm/>. The DTM and ortho products are listed in the PDS cumulative
  indexes `DTMCUMINDEX` and `RDRCUMINDEX` (volume MROHR_0001). HiRISE images are in the
  public domain; the team asks for the credit "NASA/JPL/University of Arizona"
  (<https://hirise.lpl.arizona.edu/media/usage.php>).
- **Reference grid and QA.** The pixel grid (Mars 2000 sphere, 512 px tiles) matches Esri's
  *HiRISE Local Set* layers (`OnMars/HiRISELS`, `OnMars/HiRISE_DEM`), which OpenSpace used
  before (`hirisels.asset`). Esri's tiles were used only to choose the grid, to check
  which DTMs it already covered, and as a QA comparison. No Esri pixels are in these
  mosaics.

## Papers

- McEwen, A. S., et al. (2007). Mars Reconnaissance Orbiter's High Resolution Imaging
  Science Experiment (HiRISE). *J. Geophys. Res.*, 112, E05S02.
  doi:10.1029/2005JE002605
- Kirk, R. L., et al. (2008). Ultrahigh resolution topographic mapping of Mars with MRO
  HiRISE stereo images: Meter-scale slopes of candidate Phoenix landing sites.
  *J. Geophys. Res.* doi:10.1029/2007JE003000. This paper describes how the HiRISE DTMs
  are produced.
- Seidelmann, P. K., et al. (2002). Report of the IAU/IAG Working Group on Cartographic
  Coordinates and Rotational Elements of the Planets and Satellites: 2000. *Celestial
  Mechanics and Dynamical Astronomy*, 82, 83–110. This report defines the Mars 2000
  reference sphere (3,396,190 m) the mosaics use. *(Citation not re-checked; confirm
  before publication.)*
- Bock, A., Axelsson, E., Costa, J., Payne, G., Acinapura, M., Trakinski, V., Emmart, C.,
  et al. (2020). OpenSpace: A System for Astrographics. *IEEE Transactions on
  Visualization and Computer Graphics*, 26(1), 633–642. doi:10.1109/TVCG.2019.2934259

## Computing and storage

- **National Research Platform (NRP).** The per-DTM processing and the mosaic assembly ran
  on the NRP Nautilus cluster. Wording required by the NRP Acceptable Use Policy
  (<https://nrp.ai/NRP-AUP.pdf>):

  > This work used resources available through the National Research Platform (NRP) at the
  > University of California, San Diego. NRP has been developed, and is supported in part,
  > by funding from National Science Foundation, from awards 1730158, 1540112, 1541349,
  > 1826967, 2112167, 2100237, and 2120019, as well as additional funding from community
  > partners.

  Citation requested by NRP (<https://nrp.ai/documentation/userdocs/start/faq/>):
  Weitzel, D., Graves, A., Albin, S., Zhu, H., Wuerthwein, F., Tatineni, M., Mishin, D.,
  Khoda, E., Sada, M., Smarr, L., DeFanti, T., and Graham, J. (2025). The National Research
  Platform: Stretched, Multi-Tenant, Scientific Kubernetes Cluster. In *Practice and
  Experience in Advanced Research Computing 2025 (PEARC '25)*, article 69. ACM.
  doi:10.1145/3708035.3736060
- **Globus** moved the finished mosaics from NRP to the AMNH OpenSpace data share
  (<https://www.globus.org>).

## Software

- **GDAL**: reprojection, MRF, LERC and PNG encoding. GDAL/OGR contributors. *GDAL/OGR
  Geospatial Data Abstraction software Library*. Open Source Geospatial Foundation.
  <https://gdal.org>, doi:10.5281/zenodo.5884351. The NRP jobs used GDAL 3.13.4 (image
  `ghcr.io/osgeo/gdal:ubuntu-small-3.13.4`).
- **MRF (Meta Raster Format)** and its `can` tool for the canned indexes, from NASA GIBS
  (<https://github.com/nasa-gibs/mrf>, Apache 2.0).
- **LERC (Limited Error Raster Compression)** by Esri, contributed to MRF under Apache 2.0.
  The DEM is stored with a maximum error of 0.1 m.
- **AHTSE** with mod_mrf serves the tiles. Setup scripts and configs are from
  OpenSpace-AHTSE (<https://github.com/OpenSpace/OpenSpace-AHTSE>).
- **OpenSpace** displays the layers (<https://www.openspaceproject.com>).

## Processing, in brief

1. The inventory is built from the PDS indexes. Each DTM is paired with its ortho, and
   superseded versions are dropped.
2. Each DTM and ortho is warped from its PDS label georeferencing onto the global grid
   (bilinear, Float32 meters above the areoid for the DEM, 8-bit ortho). The ortho uses
   its DTM's projection.
3. Tiles are added to two global MRFs: the DEM as LERC (max error 0.1 m), the ortho as PNG
   (lossless). Overlaps are resolved by priority, and overviews are built.

Scripts: <https://github.com/OpenSpace/scripts/tree/master/mars-imports/hirise>.
