"""Pack the code a pod needs (plus inventory.csv) and upload it for nrp/job.yaml.

  AWS_PROFILE=nrp S3_BUCKET=... python3 nrp/pack.py [--dry-run]

Uploads s3://$S3_BUCKET/hirise/code/mars-imports.tar.gz through the public endpoint.
Also packs the MRF `can` binary ($MRF_BIN/can, default ~/bin/can) as mars-imports/bin/can
for the assembly pod; it needs only libstdc++, which the GDAL image has.
Credentials: ~/.aws/credentials (profile named by AWS_PROFILE), never in this repo.
"""

import argparse
import os
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # mars-imports/
sys.path.insert(0, str(HERE))

BIN = Path(os.environ.get("MRF_BIN", Path.home() / "bin"))
PARTS = ["common", "hirise/per_dtm", "hirise/mrf", "hirise/nrp", "hirise/data/inventory.csv"]


def build(path: Path) -> list:
    names = []
    with tarfile.open(path, "w:gz") as tar:
        for part in PARTS:
            src = ROOT / part
            files = [src] if src.is_file() else sorted(p for p in src.rglob("*")
                                                         if p.is_file() and "__pycache__" not in p.parts)
            for f in files:
                arc = "mars-imports/" + f.relative_to(ROOT).as_posix()
                tar.add(f, arcname=arc)
                names.append(arc)
        can = BIN / "can"
        if not can.is_file():
            raise SystemExit(f"{can} not found (set MRF_BIN): the assembly pod needs it")
        tar.add(can, arcname="mars-imports/bin/can")
        names.append("mars-imports/bin/can")
    return names


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as d:
        tgz = Path(d) / "mars-imports.tar.gz"
        names = build(tgz)
        print(f"{len(names)} files, {tgz.stat().st_size / 1e6:.2f} MB")
        if a.dry_run:
            print("\n".join(names))
            return 0
        import s3
        s3.configure(inside=False)
        key = f"{os.environ['S3_BUCKET']}/hirise/code/mars-imports.tar.gz"
        s3.put(tgz, key)
        print(f"uploaded s3://{key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
