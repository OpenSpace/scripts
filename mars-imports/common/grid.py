"""Global equirectangular grids, compatible with ESRI's HiRISE Local Set tiling.

Tiling scheme: origin (-180, 90), rows top to bottom, 512 px tiles. Level z is
640 * 2**z px wide by 320 * 2**z px high, so level 0 is 640 x 320 px. ESRI's
HiRISE DEM tops out at level 15 (~1.02 m/px), the ortho at level 17 (~0.25 m/px).
The ortho grid is the DEM grid subdivided exactly 4x.
"""

import math
from dataclasses import dataclass

from .crs import MARS_RADIUS_M

TILE = 512


def level_res(z: int) -> float:
    """Degrees per pixel at tiling level z."""
    return 360.0 / (640 * 2 ** z)


def level_res_m(z: int) -> float:
    """Meters per pixel at the equator at level z."""
    return math.radians(level_res(z)) * MARS_RADIUS_M


@dataclass(frozen=True)
class GlobalGrid:
    name: str
    top_level: int

    @property
    def res(self) -> float:
        return level_res(self.top_level)

    @property
    def size(self) -> tuple:
        return 640 * 2 ** self.top_level, 320 * 2 ** self.top_level

    def pixel(self, lat: float, lon180: float) -> tuple:
        """(col, row) of the pixel containing (lat, lon) at the top level."""
        return int((lon180 + 180.0) / self.res), int((90.0 - lat) / self.res)

    def tile(self, lat: float, lon180: float, z: int = None) -> tuple:
        """(z, row, col) of the tile containing (lat, lon), TMS order z/y/x."""
        z = self.top_level if z is None else z
        r = level_res(z)
        return z, int((90.0 - lat) / r) // TILE, int((lon180 + 180.0) / r) // TILE

    def snap_bounds(self, west: float, south: float, east: float, north: float,
                    z: int = None, multiple: int = 1) -> tuple:
        """Bounds snapped outward to the grid at level z, in whole multiples of
        `multiple` pixels (e.g. 512 for whole tiles). Returns (west, south, east, north)."""
        z = self.top_level if z is None else z
        step = level_res(z) * multiple
        x0 = -180.0 + math.floor((west + 180.0) / step) * step
        x1 = -180.0 + math.ceil((east + 180.0) / step) * step
        y1 = 90.0 - math.floor((90.0 - north) / step) * step
        y0 = 90.0 - math.ceil((90.0 - south) / step) * step
        return x0, y0, x1, y1


DEM_GRID = GlobalGrid("hirise_dem", 15)  # 20,971,520 x 10,485,760, Float32 LERC in the MRF
ORTHO_GRID = GlobalGrid("hirise_ortho", 17)  # 83,886,080 x 41,943,040, Byte
assert ORTHO_GRID.size[0] == 4 * DEM_GRID.size[0]
