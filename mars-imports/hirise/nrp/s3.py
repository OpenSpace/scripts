"""Minimal S3 access through GDAL's /vsis3/ (no extra packages in the pod image).

Credentials come from the usual AWS variables (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY,
from a Kubernetes Secret in pods) or ~/.aws/credentials with AWS_PROFILE locally.

  configure(inside=True)    # pods: NRP's in-cluster endpoint, plain http
  configure(inside=False)   # elsewhere: the public https endpoint
  put(local_path, "bucket/key"); get("bucket/key", local_path); exists("bucket/key")
"""

import os
from pathlib import Path

from osgeo import gdal

# NRP Ceph S3, East pool (nearest the AMNH FIONA). https://nrp.ai/documentation/userdocs/storage/ceph-s3/
ENDPOINTS = {"inside": "rook-ceph-rgw-easts3.rook-east", "outside": "s3-east.nrp-nautilus.io"}
CHUNK = 16 << 20


def configure(inside: bool) -> None:
    endpoint = os.environ.get("S3_ENDPOINT") or ENDPOINTS["inside" if inside else "outside"]
    gdal.SetConfigOption("AWS_S3_ENDPOINT", endpoint)
    # the inside endpoint is plain http; S3_ENDPOINT / S3_HTTPS override both
    gdal.SetConfigOption("AWS_HTTPS", os.environ.get("S3_HTTPS") or ("NO" if inside else "YES"))
    gdal.SetConfigOption("AWS_VIRTUAL_HOSTING", "FALSE")  # path-style requests
    gdal.SetConfigOption("CPL_VSIS3_CHUNK_SIZE", "50")  # MB per multipart part
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "2")


def _vsi(key: str) -> str:
    return "/vsis3/" + key.lstrip("/")


def put(local: Path, key: str) -> int:
    """Upload one file; returns its size."""
    out = gdal.VSIFOpenL(_vsi(key), "wb")
    if out is None:
        raise IOError(f"cannot open s3://{key} for writing")
    n = 0
    try:
        with open(local, "rb") as f:
            while chunk := f.read(CHUNK):
                if gdal.VSIFWriteL(chunk, 1, len(chunk), out) != len(chunk):
                    raise IOError(f"short write to s3://{key}")
                n += len(chunk)
    finally:
        if gdal.VSIFCloseL(out) != 0:
            raise IOError(f"upload of s3://{key} failed on close")
    return n


def get(key: str, local: Path) -> int:
    f = gdal.VSIFOpenL(_vsi(key), "rb")
    if f is None:
        raise IOError(f"cannot open s3://{key}")
    Path(local).parent.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        with open(local, "wb") as out:
            while True:
                chunk = gdal.VSIFReadL(1, CHUNK, f)
                if not chunk:
                    break
                out.write(chunk)
                n += len(chunk)
    finally:
        gdal.VSIFCloseL(f)
    return n


def get_dir(prefix: str, local_dir: Path, threads: int = 8, chunk_mb: int = 32) -> int:
    """Download every object under s3://prefix/ into local_dir; returns the bytes there.

    One connection to NRP S3 gives ~5 MB/s, inside the cluster too, so get() is slow for
    large files. gdal.Sync splits large objects into chunk_mb ranges and fetches them on
    `threads` connections at once (GDAL >= 3.1).
    """
    local_dir = Path(local_dir)
    local_dir.mkdir(parents=True, exist_ok=True)
    opts = [f"NUM_THREADS={threads}", f"CHUNK_SIZE={chunk_mb << 20}"]
    if not gdal.Sync(_vsi(prefix).rstrip("/") + "/", str(local_dir), options=opts):
        raise IOError(f"download of s3://{prefix}/ failed")
    return sum(p.stat().st_size for p in local_dir.iterdir() if p.is_file())


def exists(key: str) -> bool:
    return gdal.VSIStatL(_vsi(key)) is not None


def remove(key: str) -> None:
    gdal.Unlink(_vsi(key))
