import struct, numpy as np, os
from osgeo import gdal
gdal.UseExceptions()
out = "/tmp/injecttile"; os.makedirs(out, exist_ok=True)
p = out + "/e.mrf"
a = np.zeros((512, 512), np.float32); a[248:264, 248:264] = -3000
ds = gdal.GetDriverByName("MRF").Create(p, 512, 512, 1, gdal.GDT_Float32,
        ["COMPRESS=LERC", "BLOCKSIZE=512", "OPTIONS=LERC_PREC=0.1"])
ds.GetRasterBand(1).SetNoDataValue(-99999)        # so 0 is a real value and the tile gets written
ds.GetRasterBand(1).WriteArray(a)
ds = None
off, size = struct.unpack(">QQ", open(out + "/e.idx", "rb").read(16))
data = open(out + "/e.lrc", "rb").read()[off:off + size]
dst = "/mnt/c/Users/micah/AppData/Local/Temp/claude/s/510088337232/scratchpad/inject_dem_512_f32.lrc"
open(dst, "wb").write(data)
print("tile bytes", size, data[:8])
