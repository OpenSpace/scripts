// Read a row across a DTM edge with OpenSpace's GDAL 2.4.1, as OpenSpace would.
#include "gdal_priv.h"
#include <cstdio>
#include <vector>
#include <cmath>
int main(int argc, char** argv) {
    GDALAllRegister();
    CPLSetConfigOption("GDAL_HTTP_UNSAFESSL", "YES");
    printf("GDAL %s\n", GDALVersionInfo("RELEASE_NAME"));
    GDALDataset* ds = (GDALDataset*)GDALOpen(argv[1], GA_ReadOnly);
    if (!ds) { printf("open failed\n"); return 1; }
    GDALRasterBand* b = ds->GetRasterBand(1);
    int ok; double nd = b->GetNoDataValue(&ok);
    printf("nodata %g (set %d), overviews %d\n", nd, ok, b->GetOverviewCount());
    double gt[6]; ds->GetGeoTransform(gt);
    double lat = atof(argv[2]), lon0 = atof(argv[3]), lon1 = atof(argv[4]);
    int ov = atoi(argv[5]);
    GDALRasterBand* o = ov < 0 ? b : b->GetOverview(ov);
    double sx = (double)ds->GetRasterXSize() / o->GetXSize();
    int x0 = (int)((lon0 - gt[0]) / gt[1] / sx), x1 = (int)((lon1 - gt[0]) / gt[1] / sx), y = (int)((lat - gt[3]) / gt[5] / sx);
    std::vector<float> a(x1 - x0);
    if (o->RasterIO(GF_Read, x0, y, x1 - x0, 1, a.data(), x1 - x0, 1, GDT_Float32, 0, 0) != CE_None) { printf("read failed\n"); return 1; }
    int zero = 0, near0 = 0, valid = 0; float mn = 1e30f, mx = -1e30f;
    for (float v : a) {
        if (v == 0.0f) zero++;
        else if (std::fabs(v) < 500) { near0++; if (near0 <= 8) printf("  near-zero %g\n", v); }
        else { valid++; mn = v < mn ? v : mn; mx = v > mx ? v : mx; }
    }
    printf("level %d: %zu px: exact0 %d, |v|<500 non-zero %d, valid %d (%g..%g)\n", ov, a.size(), zero, near0, valid, mn, mx);
    GDALClose(ds);
    return 0;
}
