"""Read the Astromaterials 3D XCT TIFF stack into one uint16 array [z, y, x] (cached as .npy)."""
import glob
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import tifffile


def load_stack(src, cache=None):
    if cache and os.path.exists(cache):
        return np.load(cache, mmap_mode="r")
    files = sorted(glob.glob(os.path.join(src, "*.tif")))
    first = tifffile.imread(files[0])
    vol = np.empty((len(files),) + first.shape, first.dtype)
    def rd(i):
        vol[i] = tifffile.imread(files[i])
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(rd, range(len(files))))
    if cache:
        np.save(cache, vol)
    return vol
