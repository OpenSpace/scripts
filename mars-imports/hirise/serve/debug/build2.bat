@call "C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat" >nul
cl /nologo /EHsc /O2 /I C:\os\OpenSpace\modules\globebrowsing\ext\gdal\include probe2.cpp /link C:\os\OpenSpace\modules\globebrowsing\ext\gdal\lib\gdal_i.lib
