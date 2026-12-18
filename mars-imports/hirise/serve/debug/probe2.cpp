#include "gdal_priv.h"
#include <cstdio>
#include <vector>
#include <cmath>
int main(int argc, char** argv) {
    GDALAllRegister();
    CPLPushErrorHandler(CPLQuietErrorHandler);
    for (int i = 1; i < argc; i++) {
        GDALDataset* ds = (GDALDataset*)GDALOpen(argv[i], GA_ReadOnly);
        if (!ds) { printf("%s: OPEN FAILED (%s)\n", argv[i], CPLGetLastErrorMsg()); continue; }
        GDALRasterBand* b = ds->GetRasterBand(1);
        int n = ds->GetRasterXSize() * ds->GetRasterYSize();
        std::vector<float> a(n);
        CPLErr e = b->RasterIO(GF_Read, 0, 0, ds->GetRasterXSize(), ds->GetRasterYSize(), a.data(), ds->GetRasterXSize(), ds->GetRasterYSize(), GDT_Float32, 0, 0);
        int z = 0, nz = 0; for (float v : a) { if (v == 0) z++; else if (std::fabs(v) < 500) nz++; }
        printf("%s: %s %dx%d type %s, read %s, zeros %d, near-zero %d\n", argv[i], ds->GetDriver()->GetDescription(), ds->GetRasterXSize(), ds->GetRasterYSize(), GDALGetDataTypeName(b->GetRasterDataType()), e == CE_None ? "ok" : "ERR", z, nz);
        GDALClose(ds);
    }
}
