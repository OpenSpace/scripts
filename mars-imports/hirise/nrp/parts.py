"""Split an MRF data file into parts for publishing, and join the parts back.

Why: Globus (the GCP sidecar) reads one file at a time in small blocks, and a Ceph RBD volume
answers each small read slowly (one stream ~8 MB/s, measured 2026-12-18), so one 840 GB .ppg
would take days to send and as long again to checksum. Big reads on many streams run at
~130 MB/s, so we split with those and let Globus move many smaller files at once.

Layout: part k (k = 0, 1, ...) holds bytes [k*SIZE, (k+1)*SIZE + OVERLAP) of the data file
(the last part ends at the end of the file). The OVERLAP is larger than any tile, so a tile
that starts in [k*SIZE, (k+1)*SIZE) lies entirely inside part k, and no index scan is needed.
mod_mrf serves this with one `DataFile <part> <start> <size>` line per part (overlapping ranges
are allowed; the first entry that holds the whole tile is read). The .idx/.ix are unchanged:
their offsets still refer to the single data file.

The data file is append-only, so once a part is complete (the file reaches its full extent),
its bytes never change: an update only adds parts and regrows the last one.

Both directions work in place on the same volume (the full ortho nearly fills the PVC), with
at most one part of extra space, and resume after a crash:
  split: from the last part down, copy it out (.tmp, fsync, rename), then truncate the data
         file to that part's start + OVERLAP; part 0 is the remaining file, renamed.
  join:  part 0 becomes the data file; append each next part's bytes after its overlap,
         then delete that part.
"""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SIZE = int(os.environ.get("PART_GB", "16")) << 30
OVERLAP = 8 << 20          # > the largest tile (512x512 Float32 LERC or PNG is ~1 MB at worst)
CHUNK = 64 << 20           # one read; 64 MB reads ran at ~46 MB/s per stream on RBD
THREADS = int(os.environ.get("PART_THREADS", "16"))


def part_path(data: Path, k: int) -> Path:
    return data.with_name(f"{data.name}.{k:03d}")


def parts(data: Path) -> list:
    """Existing part files of `data`, in order."""
    pat = re.compile(re.escape(data.name) + r"\.(\d{3})$")
    found = sorted((int(m.group(1)), p) for p in data.parent.iterdir() if (m := pat.match(p.name)))
    return [p for _, p in found]


def ranges(total: int) -> list:
    """(start, length) of each part for a data file of `total` bytes."""
    n = max(1, -(-max(total - OVERLAP, 1) // SIZE))
    return [(k * SIZE, min((k + 1) * SIZE + OVERLAP, total) - k * SIZE) for k in range(n)]


def _copy(src: Path, dst: Path, src_off: int, dst_off: int, length: int) -> None:
    """Copy bytes with many big reads at once (RBD is fast only that way)."""
    fi, fo = os.open(src, os.O_RDONLY), os.open(dst, os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        def one(o):
            n = min(CHUNK, length - o)
            buf = os.pread(fi, n, src_off + o)
            if len(buf) != n:
                raise IOError(f"short read from {src} at {src_off + o}")
            os.pwrite(fo, buf, dst_off + o)
        with ThreadPoolExecutor(THREADS) as pool:
            list(pool.map(one, range(0, length, CHUNK)))
        os.fsync(fo)
    finally:
        os.close(fi)
        os.close(fo)


def split(data: Path, log=print) -> list:
    """Turn `data` into parts, in place. Returns the part paths. Safe to rerun."""
    existing = parts(data)
    if not data.exists():
        if existing:
            return existing                      # already split
        raise FileNotFoundError(data)
    # The full size: the data file grows back only by appending, so the highest part tells it.
    total = data.stat().st_size
    if existing:                                 # resuming: data was truncated already
        k = int(existing[-1].name[-3:])
        total = max(total, k * SIZE + existing[-1].stat().st_size)
    rs = ranges(total)
    for k in range(len(rs) - 1, 0, -1):
        start, length = rs[k]
        p = part_path(data, k)
        if not (p.exists() and p.stat().st_size == length):
            tmp = p.with_name(p.name + ".tmp")
            tmp.unlink(missing_ok=True)
            _copy(data, tmp, start, 0, length)
            tmp.rename(p)
            log(f"split: {p.name} {length / 1e9:.1f} GB")
        if data.stat().st_size > start + OVERLAP:
            os.truncate(data, start + OVERLAP)
    data.rename(part_path(data, 0))
    log(f"split: {data.name} -> {len(rs)} parts of up to {SIZE >> 30} GB")
    return parts(data)


def join(data: Path, log=print) -> None:
    """Join the parts back into `data`, in place. Safe to rerun."""
    ps = parts(data)
    if not ps:
        return                                   # nothing to join
    if not data.exists():
        ps[0].rename(data)
        ps = ps[1:]
    for p in ps:
        start = int(p.name[-3:]) * SIZE
        length = p.stat().st_size
        if data.stat().st_size != start + length:  # not yet appended (or half done)
            os.truncate(data, start + OVERLAP)
            _copy(p, data, OVERLAP, start + OVERLAP, length - OVERLAP)
        p.unlink()
    log(f"join: {data.name} {data.stat().st_size / 1e9:.1f} GB from {len(ps) + 1} parts")


def datafile_lines(data_name: str, sizes: list, root: str) -> str:
    """mod_mrf DataFile lines for parts of the given sizes, served from `root` on the server."""
    return "".join(f"DataFile {root}{data_name}.{k:03d} {k * SIZE} {size}\n"
                   for k, size in enumerate(sizes))


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] not in ("split", "join"):
        sys.exit("usage: parts.py split|join DATAFILE   (e.g. join HiRISE_Ortho.ppg next to its parts)")
    (split if sys.argv[1] == "split" else join)(Path(sys.argv[2]))
