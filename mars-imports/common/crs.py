"""Mars coordinate reference: horizontal CRS and vertical datums.

Horizontal frame: planetocentric latitude, east longitude, on the IAU Mars 2000
sphere (radius 3,396,190 m). Longitudes in outputs run -180..180. This is the
same CRS as ESRI's HiRISE Local Set and OpenSpace's Mars layers.

Vertical datums differ between sources, and mixing them silently puts rovers
kilometers above or below the terrain. Every height product states its datum
with one of the VERTICAL_* names below, in its sidecar.
"""

MARS_RADIUS_M = 3396190.0

MARS_2000_SPHERE_WKT = (
    'GEOGCS["GCS_Mars_2000_Sphere",DATUM["D_Mars_2000_Sphere",'
    'SPHEROID["Mars_2000_Sphere_IAU_IAG",3396190.0,0.0]],PRIMEM["Reference_Meridian",0.0],'
    'UNIT["Degree",0.0174532925199433]]'
)

# Vertical datums (values for a sidecar's "vertical_datum" field).
VERTICAL_AREOID = "areoid"  # height above the MOLA areoid (geoid); HiRISE DTM elevations
VERTICAL_SPHERE = "sphere_3396190"  # height above the 3,396,190 m sphere; OpenSpace globe radius
VERTICAL_RADIUS = "radius"  # distance from Mars' center; SPICE body-fixed positions


def lon180(lon: float) -> float:
    """East longitude in -180..180."""
    lon = (lon + 180.0) % 360.0 - 180.0
    return 180.0 if lon == -180.0 else lon


def lon360(lon: float) -> float:
    """East longitude in 0..360."""
    return lon % 360.0
