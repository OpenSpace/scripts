# HiRISE global DEM + ortho mosaic

This is the HiRISE stage of [mars-imports](../README.md). It turns every public
equirectangular HiRISE DTM into:

- **Per-DTM COGs on the global grid:** a Float32 DEM (meters above the areoid) and a Byte
  ortho, each with a JSON sidecar. These are the full-precision copies that other
  mars-imports stages pull from.
- **Two global MRFs:** an Int16 DEM and a grayscale ortho, on the same grid as ESRI's HiRISE
  Local Set, served by OpenSpace-AHTSE.

The plan is in the Claude Doc "HiRISE global DEM + ortho mosaic plan". Polar-stereographic
DTMs are listed in the inventory but left out of v1.

## Phase 1: inventory ([inventory/](inventory/))

```
python inventory/build_inventory.py            # full run, cached and resumable
python inventory/build_inventory.py --limit 20 --out data/test/inventory.csv
```

It writes `data/inventory.csv` (one row per DTM) and `data/inventory_summary.json`.

- **Sources:** the PDS cumulative indexes `DTMCUMINDEX` and `RDRCUMINDEX`, one directory
  listing per DTM (for file sizes and release dates), and ESRI ortho tiles sampled at 5
  points inside each footprint (`esri_points_covered`, `in_esri`).
- **DTM versions:** only the highest version per DTM directory is kept. The older ones
  are listed in `superseded`.
- **Ortho choice:** `chosen_*` is the later of the two stereo images, using `RED_A` or else
  `RED_B`. If the later image has no full-resolution ortho, the other image is used.
- **Overlaps:** `overlap_ids` lists other DTMs whose footprint covers this one's probe
  points. For those DTMs, the ESRI result may come from the neighbor.
- **Caches:** network results are cached in `data/cache/`. Delete a cache file to refetch.

## Phase 2: stereo-choice check ([stereo_check/](stereo_check/))

```
python stereo_check/select_sample.py           # Windows or WSL, needs pandas
python3 stereo_check/stereo_check.py --fine    # WSL, needs GDAL + numpy only
```

The check compared both reduced orthos against ESRI's ortho in three 1 km windows per DTM
at 1 m/px, searching ±6 px shifts for the best alignment. On 16 DTMs:

- ESRI used one image per DTM.
- The later image matched ESRI's pick for 13 of 15 DTMs, and lower emission angle for 7 of 15.
- Our placement looked offset 1–3 m east and south of ESRI. Phase 3 traced this to pixel
  conventions (below): it was 1.5 pixels of the reduced orthos.

## Phase 3: local prototype

Runs in WSL on ext4 (`~/mars-imports-work/hirise`, override with `HIRISE_WORK`; the MRFs
can go elsewhere with `HIRISE_MRF_DIR`). Needs GDAL and numpy, plus `can` in `~/bin`
(override with `MRF_BIN`).

```
python3 per_dtm/process_dtm.py --dtm-id DTEED_008884_1845_020000_1845_A01 ...  # COGs + tile packages
python3 mrf/tiles.py cut DTM_ID ...            # (re)cut packages from existing COGs
python3 qa/measure_offsets.py                  # offsets vs ESRI and DEM vs ortho -> sidecars
python3 mrf/assemble.py create                 # empty global MRFs, sparse .idx
python3 mrf/assemble.py add                    # append packages (any order)
python3 mrf/assemble.py resolve                # merge pages several DTMs touch, by priority
python3 mrf/assemble.py overviews              # overviews over changed pages, all cores
python3 qa/check_mrf.py                        # lossless round trip, overviews
python3 mrf/assemble.py can                    # canned .ix
python3 mrf/assemble.py publish /var/www/openspace/Mars
python3 qa/check_mrf.py --url http://localhost/Mars   # served tiles, as a client decodes them
python3 qa/profile_job.py --cpus 4 --fresh DTM_ID      # CPU/RAM profile to size NRP requests
```

GDAL threads come from `HIRISE_THREADS` (default: all cores this process may use). In a
Kubernetes pod, set it to the CPU request: the CPU limit is a quota, so the pod still sees
every core of the node.

Webconf templates are in [serve/](serve/). [serve/openspace/](serve/openspace/) has a test
asset (`hirise_local.asset`) that adds both local layers to Mars in OpenSpace, next to
ESRI's `HiRISE-LS` layers for comparison. Test DTMs, all in ESRI's set with no overlaps:
DTEEC_032206_1675_031850_1675_A01 (1 m, Coprates Chasma slopes, −12.6°),
DTEED_008884_1845_020000_1845_A01 (2 m, 4.3°) and DTEEC_026076_2320_026419_2320_A01
(1 m, 51.7°).

### Building can

GDAL 3.4.1 doesn't ship `mrf_apps`. `can` is in
[nasa-gibs/mrf](https://github.com/nasa-gibs/mrf) (`mrf_apps/`) and builds on its own.
(`mrf_insert` was used before the package-based assembly and is no longer needed.)

### NRP

[nrp/](nrp/) runs the per-DTM step as one Indexed Job (namespace `amnh-openspace-hub`):

```
AWS_PROFILE=nrp S3_BUCKET=... python3 nrp/pack.py        # code + inventory.csv -> S3
S3_BUCKET=... nrp/submit.sh hirise-test 408 1 1 1        # one pod: v1 index 408, keep COGs
S3_BUCKET=... nrp/submit.sh hirise-v1 0 1203 30          # the whole v1 list, 30 at a time
```

Pods use `ghcr.io/osgeo/gdal:ubuntu-small-latest`, fetch the code tarball, run
`nrp/task.py` and upload tile packages and sidecars to the S3 East pool
(`s3://$S3_BUCKET/hirise/`, layout in `nrp/task.py`). Credentials: the `hirise-s3` Secret
(`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`) in pods, `~/.aws/credentials` locally.
Sizing from `qa/profile_job.py`: 2 CPU / 8 GiB / 30 GiB scratch, requests = limits (the
largest DTM peaked at 7.7 GB RSS, 23 min). Assembly runs as one pod on the AMNH FIONA
(nrp-fiona-001) with a local persistent volume (planned).

### Findings

- **Pixel convention.** `SAMPLE/LINE_PROJECTION_OFFSET` are 1-based pixel-center
  coordinates: ulx = (0.5 − S)·s, uly = (L − 0.5)·s. RED_A and RED_C orthos of the same
  image only line up under this reading (6 windows on 2 DTMs, scatter < 0.05 px, both
  axes). GDAL's PDS driver defaults to −(S + 0.5)·s, one native pixel too far northwest.
  `common.hirise.configure_gdal` sets `PDS_*ProjOffset_Shift=-0.5`, and
  `process_dtm.py` checks every source's origin against its label.
- **ESRI's layers** follow different conventions: its DEM matches GDAL's default (1 DTM
  pixel northwest of ours, heights identical), and its ortho matches the JP2 header
  (half an ortho pixel southeast). So ESRI's own DEM and ortho disagree by 1.5 ortho
  pixels.
- **Ortho radius.** Some ortho labels round `A_AXIS_RADIUS` (3384.42 vs the DTM's
  3384.4165 km), which at 51.7° moves the ortho 3.2 m south. The ortho is warped with the
  DTM's SRS instead. After both fixes, the measured offsets against ESRI are exactly the
  convention differences above.
- **Assembly is package-based (2026-12-15).** The first version merged each DTM into the
  MRF page by page (read, decode, paste, re-encode, write) and patched overviews with
  `mrf_insert`: 23 min for the 3 test DTMs on one core, about 6 days for the full set.
  Now per-DTM jobs cut PNG packages and `assemble.py` appends their bytes and writes the
  MRF index itself, then builds overviews once in parallel: under 40 s for the same 3
  DTMs (cut 36 s spread over jobs, add 2 s, overviews 35 s). Base pages and all ortho
  overview levels are pixel-identical to the old build.
- **The old DEM overviews were biased** upward by about 0.9 m per level (+0.9, +1.8,
  +2.7 m at levels 1–3 against the true block means; `mrf_insert` from the Float32 COG).
  This was the +3–4 m against ESRI at z11 in `check_mrf`. The new DEM overviews average
  the served Int16 base (mean error ~0, within rounding).
- **MRF checks.** Both layers are PNG pages and round-trip bit-exact. Overviews have data at every level. Canned indexes: 5.9 MB (DEM) and
  94 MB (ortho) for 17.9 and 286 GB nominal. mod_mrf serves them with `CannedIndex On`.
- **Ortho is PNG, not JPEG (decided 2026-12-15).** Inside the MRF a JPEG ortho keeps nodata
  through its zero mask, but a plain decoder (GDAL WMS in OpenSpace) doesn't see the mask:
  along DTM edges thousands of nodata pixels per tile decoded as 1–16 DN and a few data
  pixels as 0, a dark fringe. PNG pages are about 2.6× the size of JPEG Q90 (449 vs 1151 MB
  for the 3 test DTMs; ZSTD was bigger still and GDAL WMS can't decode it), roughly 700 GB
  instead of 270 GB for the whole set. Converting JPEG to PNG on the fly in AHTSE was the
  rejected alternative.
- **Sizes and time** (16 threads): 50–220 s per DTM, mostly the ortho warp. About 10 MB of
  DEM pages and about 380 MB of PNG ortho pages per DTM (test set).

## Reading HiRISE products

Always open orthos through their detached `.LBL` (`common.hirise.gdal_source`), call
`common.hirise.configure_gdal(gdal)` first, and warp an ortho with its DTM's SRS. See
`common/hirise.py`.
