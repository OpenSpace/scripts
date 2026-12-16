"""Rules for reading HiRISE PDS products correctly.

Orthoimages (*_ORTHO.JP2): never let GDAL georeference the JP2 by itself.
Its embedded geoJP2/GML header is wrong for many products:
  * with CENTER_LATITUDE != 0, GDAL reads the center latitude as the latitude
    of origin and places the image off by that many degrees (10 deg ~ 600 km);
  * its origin follows a different pixel convention (see below).
The OpenSpace local-patch guide repairs the header with the USGS `fix_jp2` tool.
Instead, open the detached .LBL: GDAL's PDS driver reads the projection from it
and pulls the pixels from the JP2.

DTMs (DTE*.IMG) carry an attached PDS label, so GDAL's PDS driver reads them
directly. Their values are elevations in meters above the Mars areoid.

Pixel convention (measured in the phase 3 prototype, 2026-12-15).
SAMPLE/LINE_PROJECTION_OFFSET (S, L) are in 1-based pixel-center coordinates, so
the upper-left corner is ulx = (0.5 - S) * MAP_SCALE, uly = (L - 0.5) * MAP_SCALE.
Evidence: RED_A and RED_C orthos of the same image (pixel sizes 0.25 and 1 m) only
line up under this reading, in x and y, on every window tested (scatter < 0.05 px).
GDAL's PDS driver defaults to -(S + 0.5) * s, which puts every product one native
pixel too far northwest. PDS_CONFIG below corrects that. The JP2 header encodes
-(S - 1) * s, half a pixel southeast of the truth. ESRI's HiRISE DEM matches GDAL's
default, and ESRI's ortho matches the JP2 header.

Projection radius: ortho labels sometimes round A_AXIS_RADIUS (3384.42 vs the DTM's
3384.4165045 km), or state the equatorial radius (PDS ERRATA.TXT, 9 Nov 2015). The
ortho's pixels sit in the DTM's projected space, so warp the ortho with the DTM's
SRS (ortho_srs_from_dtm). At 51.7 deg the rounding alone moves an ortho 3.2 m.
"""

from pathlib import PurePosixPath

from .crs import VERTICAL_AREOID

DTM_VERTICAL_DATUM = VERTICAL_AREOID

PDS_ROOT = "https://hirise-pds.lpl.arizona.edu/PDS/"

# GDAL config for the PDS driver: ulx = (0.5 - S) * s, uly = (L - 0.5) * s.
PDS_CONFIG = {"PDS_SampleProjOffset_Shift": "-0.5", "PDS_LineProjOffset_Shift": "-0.5"}


def configure_gdal(gdal) -> None:
    """Apply PDS_CONFIG process-wide. Call once before opening any HiRISE product."""
    for k, v in PDS_CONFIG.items():
        gdal.SetConfigOption(k, v)


def expected_origin(label: dict) -> tuple:
    """(ulx, uly) in projected meters from a parsed label, per the convention above."""
    s = float(label["MAP_SCALE"])
    return ((0.5 - float(label["SAMPLE_PROJECTION_OFFSET"])) * s,
            (float(label["LINE_PROJECTION_OFFSET"]) - 0.5) * s)


def same_projection(dtm_label: dict, ortho_label: dict) -> bool:
    """True if the ortho was projected like the DTM apart from the stated radius."""
    keys = ("MAP_PROJECTION_TYPE", "CENTER_LATITUDE", "CENTER_LONGITUDE")
    return all(str(dtm_label.get(k)).strip() == str(ortho_label.get(k)).strip() for k in keys)


def label_for(jp2) -> str:
    """Path or URL of the detached PDS label to open instead of an ortho JP2."""
    s = str(jp2)
    if not s.upper().endswith(".JP2"):
        raise ValueError(f"not a JP2: {s}")
    return s[:-4] + ".LBL"


def gdal_source(product) -> str:
    """What to hand GDAL for a HiRISE product path: the .LBL for orthos, the file itself otherwise."""
    s = str(product)
    return label_for(s) if s.upper().endswith(".JP2") else s


def obs_time_key(obs_id: str) -> int:
    """Orbit number from an observation ID such as ESP_031850_1675 (later orbit = later image)."""
    return int(PurePosixPath(obs_id).name.split("_")[1])
