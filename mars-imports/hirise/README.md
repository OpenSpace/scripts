# HiRISE global DEM + ortho mosaic

This is the HiRISE stage of [mars-imports](../README.md). It turns every public
equirectangular HiRISE DTM into:

- **Per-DTM COGs on the global grid:** a Float32 DEM (meters above the areoid) and a Byte
  ortho, each with a JSON sidecar. These are the full-precision copies that other
  mars-imports stages pull from.
- **Two global MRFs:** a Float32 LERC DEM (max error 0.1 m) and a grayscale PNG ortho, on the same grid as ESRI's HiRISE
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

[nrp/](nrp/) runs the per-DTM step as one Indexed Job (namespace `amnh-openspace-hub`),
assembles on a PVC and publishes to the Globus share. First run:

```
AWS_PROFILE=nrp S3_BUCKET=... /usr/bin/python3 nrp/pack.py   # code + inventory.csv -> S3
S3_BUCKET=... nrp/submit.sh hirise-test 408 1 1 1        # one pod: v1 index 408, keep COGs
S3_BUCKET=... nrp/submit.sh hirise-v1 0 1203 20          # the whole v1 list, 20 at a time
kubectl apply -n amnh-openspace-hub -f nrp/pvc.yaml      # 1 TiB rook-ceph-block-east, once
S3_BUCKET=... nrp/assemble.sh hirise-asm-1               # add finished DTMs (rerun any time)
S3_BUCKET=... nrp/assemble.sh hirise-asm-final final     # + resolve, overviews, can, publish
# test the layers from the share in OpenSpace, then free NRP:
S3_BUCKET=... CONFIRM=yes nrp/cleanup.sh
```

Updates (new DTM releases), after a cleanup:

```
/usr/bin/python3 inventory/build_inventory.py               # refresh data/inventory.csv
AWS_PROFILE=nrp S3_BUCKET=... /usr/bin/python3 nrp/pack.py
kubectl apply -n amnh-openspace-hub -f nrp/pvc.yaml      # fresh PVC
# new GCP endpoint for the pods (see Globus below), then:
S3_BUCKET=... nrp/assemble.sh hirise-restore restore     # pull MRFs + state, write todo.txt
S3_BUCKET=... nrp/submit.sh hirise-upd-1 todo            # only the DTMs not in the MRFs
S3_BUCKET=... nrp/assemble.sh hirise-upd-final final     # add, resolve, overviews, publish
S3_BUCKET=... CONFIRM=yes nrp/cleanup.sh
```

Pods use `ghcr.io/osgeo/gdal:ubuntu-small-3.13.4` (pinned: `-latest` pulled a 3.14 beta), fetch the code tarball, run
`nrp/task.py` and upload tile packages and sidecars to the S3 East pool
(`s3://$S3_BUCKET/hirise/`, layout in `nrp/task.py`). Credentials: the `hirise-s3` Secret
(`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`) in pods, `~/.aws/credentials` locally.
In WSL run the Python helpers with `/usr/bin/python3` (the pyenv Python has no GDAL).
Sizing from `qa/profile_job.py`: 2 CPU / 8 GiB / 30 GiB scratch, requests = limits (the
largest DTM peaked at 7.7 GB RSS, 23 min). On NRP (2026-12-17) the largest v1 DTM,
DTEEC_007951 (1.16 GB ortho, 48k x 113k px), peaked at ~7.0 GiB (30 s samples) and 9.7 GB
of scratch: 8 GiB stays for every DTM; rerun any OOM-killed one at 12 GiB. Node speed
varies a lot: that DTM took 77 min on k8s-haosu-03 (ortho warp 4,102 s), while
DTEEC_032206 took 450 s on pas.ashb and 246 s on ry-gpu-08. Pods record CPU and peak
memory (cgroup) in their sidecar; `nrp/report.py JOB` summarizes a Job against NRP's rules. Parallelism: 10 for tests and the pilot, 20 for
the full run (raise to ~30 with `kubectl patch` if PDS download times hold). NRP allows us
20-50; the limit is for the HiRISE PDS server, which every pod downloads from.

Assembly is one Job (`nrp/assembly.yaml`, 4 CPU / 8 GiB, pinned to us-east nodes) running
`nrp/assemble_task.py` on the `hirise-assembly` PVC (`nrp/pvc.yaml`; NRP approved 1 TB on
`rook-ceph-block-east`, which is xfs and expandable). Each pass downloads the packages of
every DTM with a `done/` marker that is not yet added, adds them one DTM at a time and
deletes the local copy, so the PVC holds only the MRFs. Run it while per-DTM Jobs are going
or after; the `final` pass (resolve, overviews, can, publish) runs once per campaign,
because overviews append new page copies each time. Every pass also writes
`s3://.../hirise/todo.txt`: the v1 DTMs that are neither added nor done nor failed.
`nrp/submit.sh NAME todo` freezes a copy (`nrp/todo.py`) and runs exactly those.

#### Globus

Share "AMNH OpenSpace Mirror" (guest collection 802c32e2-5831-11ea-971b-021304b0cca7):

| folder | contents |
|---|---|
| `/Mars/HiRISE-LS-V2/` | `HiRISE_Ortho.mrf`, `.ix`, data in parts `.ppg.000`, `.001`, ..., `HiRISE-LS-V2.webconf` (served) |
| `/Mars/HiRISE-LS-DEM-V2/` | `HiRISE_DEM.mrf`, `.ix`, parts `.lrc.000`, ..., `HiRISE-LS-DEM-V2.webconf` (served) |
| `/Mars/HiRISE-assembly-state/` | `assembly.sqlite`, `pieces/`, `published.json` (for updates) |

`SHARE_SUFFIX=-TEST nrp/assemble.sh NAME final` publishes to `-TEST` copies of all three
folders instead (state included, so a test never becomes the restore point for updates);
the service account has rw on those too. `nrp/cleanup.sh` checks only the real folders.
Server webconfs: `serve/HiRISE-LS-V2.webconf` and `serve/HiRISE-LS-DEM-V2.webconf` (plus
`-TEST` copies); AHTSE's genconf maps webconf name = data folder = URL `/Mars/<name>/tile/`.
They point at the server's data root, `/openspace_data/Mars/<name>/`. On the server they go in
`/usr/lib64/httpd/webconf/Mars/`, each with a `<Directory /openspace_data/Mars/<name>>`
block in `ahtse.conf`.

Only the header, the data file and the canned `.ix` cross: Globus does not keep sparse
files, and `can -u` rebuilds the full `.idx` on restore (byte-identical, sparse).
`final` and `restore` runs get a Globus Connect Personal sidecar (`nrp/gcp_sidecar.yaml`,
native sidecar, uid 1000, without the image's `LD_PRELOAD`), so the single-attach PVC is
never handed between pods. The transfers are submitted by `nrp/globus_api.py` (standard
library only) as a **Globus service account** of the user's: Secret `globus-transfer`
(`GLOBUS_CLIENT_ID`, `GLOBUS_CLIENT_SECRET`). It owns the pods' GCP endpoint and has rw
permission on the three folders above only; no user credentials go to NRP.
`nrp/globus_svc.sh` runs globus-cli as that account (credentials read from the Secret).
The data file crosses **in parts** (`nrp/parts.py`): Globus reads one file at a time in small
blocks, and the Ceph RBD volume answers small reads at ~8 MB/s (big parallel reads: ~130 MB/s;
measured 2026-12-18), so one ~840 GB `.ppg` would take days. Publish splits the data file in
place into 16 GB parts (part k = bytes `[k*16 GiB, (k+1)*16 GiB + 8 MiB)`; the 8 MiB overlap is
larger than any tile, so every tile lies inside one part and the `.ix` is unchanged), sends
only new or changed parts, then joins the file back. The data file is append-only, so complete
parts never change and an update sends only the new parts and the regrown last one. New parts
go up under their final names; the regrown part, `.ix` and header go as `*.new` and are swapped
in, so the old `.ix` stays valid on the share. `published.json` goes last.

Publish also writes `<folder>.webconf` into each layer folder, with one mod_mrf
`DataFile <part> <start> <size>` line per part (and the DEM `EmptyTile`). After every publish,
install it on the AHTSE server and reload Apache: until then the server keeps serving the old
tiles, and only new tiles in new parts are missing. GDAL cannot open the MRF from the share
directly: join the parts first with `python3 nrp/parts.py join HiRISE_Ortho.ppg` (plain `cat`
does not work because of the overlap). Restore pulls the parts and joins them.

Setup, once per campaign (a new GCP endpoint each time; cleanup deletes the old one):

```
nrp/globus_svc.sh gcp create mapped hirise-nrp-svc      # prints the endpoint id and a setup key
kubectl -n amnh-openspace-hub create secret generic globus-gcp \
  --from-literal=GCP_ENDPOINT_ID=... --from-literal=GCP_SETUP_KEY=...
```

Once ever: the service account (app.globus.org, Settings > Developers, "Service Account"),
its Secret `globus-transfer`, and rw permissions on the three share folders for
`<client id>@clients.auth.globus.org`.

`nrp/globus.sh NAME test` starts a standalone GCP pod serving two test COGs. Test
2026-12-17 (user's own endpoint, 517 MB): checksums verified, 0 faults, ~100 MB/s
including task setup. At that rate the full set (~700 GB ortho + ~55 GB DEM) takes ~2 h.

### Findings

- **LERC nodata depends on the GDAL version.** The DEM pages are LERC2 written through a
  one-page MRF. GDAL 3.4 puts pixels equal to NoData 0 into LERC's validity mask and
  ignores NaN; GDAL 3.13 (the pod image) does the opposite, so the first NRP builds had no
  mask: nodata decoded as ~0 m and DTM edges became walls in OpenSpace (2026-12-17,
  DTEEC_007951). `tiles.encode` now checks the valid count in each page's LERC2 header and
  falls back to NaN, `tiles.decode` maps masked pixels to 0 whatever the reader fills them
  with, and `check_mrf` fails on COG nodata that decodes as ~0 m (`nodata_near0_px`).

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
  Now per-DTM jobs cut tile packages and `assemble.py` appends their bytes and writes the
  MRF index itself, then builds overviews once in parallel: under 40 s for the same 3
  DTMs (cut 36 s spread over jobs, add 2 s, overviews 35 s). Base pages and all ortho
  overview levels are pixel-identical to the old build.
- **The old DEM overviews were biased** upward by about 0.9 m per level (+0.9, +1.8,
  +2.7 m at levels 1–3 against the true block means; `mrf_insert` from the Float32 COG).
  This was the +3–4 m against ESRI at z11 in `check_mrf`. The new DEM overviews average
  the served base (Int16 then; Float32 now, see below).
- **DEM is Float32 LERC, not Int16 PNG (decided 2026-12-17).** PNG stores integers only, so
  the DEM was rounded to whole meters; HiRISE DTMs are good to well under a meter. Pages are
  raw LERC2 blobs (GDAL MRF `COMPRESS=LERC`, `LERC_PREC=0.1`, i.e. max error 0.1 m); LERC's
  validity mask decodes nodata as exactly 0, and real heights within 0.2 m of 0 m are
  stored as +-0.2 m so they cannot. AHTSE needs nothing new: mod_mrf serves page bytes
  as-is, and OpenSpace's GDAL already reads LERC (ESRI's DEM layers are LERC). Test set:
  max error 0.100 m, mean 0.05 m; vs ESRI the base median is −0.17 to +0.03 m and z11 is
  within 0.2 m. Cost: the DEM is ~4.5× bigger (129 vs 29 MB with overviews for the 3 test
  DTMs), roughly 55 GB instead of 12 GB for the full set, next to ~700 GB of ortho.
- **MRF checks.** The ortho round-trips bit-exact; the DEM within 0.1 m. Overviews have data at every level. Canned indexes: 5.9 MB (DEM) and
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
