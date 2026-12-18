"""Freeze s3://$S3_BUCKET/hirise/todo.txt (written by every assembly pass) for one per-DTM Job.

  AWS_PROFILE=nrp S3_BUCKET=... python3 nrp/todo.py NAME    # prints the number of DTMs

Copies it to hirise/todo/NAME.txt, so the Job's indices cannot shift if a later assembly
pass rewrites todo.txt. If todo/NAME.txt already exists (a resubmit, or a list uploaded by
nrp/pilot.py), it is used as is. nrp/submit.sh NAME todo calls this.
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s3  # noqa: E402


def main() -> int:
    name = sys.argv[1]
    prefix = f"{os.environ['S3_BUCKET']}/hirise"
    s3.configure(inside=os.environ.get("S3_INSIDE") == "1")
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "todo.txt"
        key = f"{prefix}/todo/{name}.txt"
        if s3.exists(key):
            s3.get(key, f)
            how = "existing list"
        else:
            s3.get(f"{prefix}/todo.txt", f)
            s3.put(f, key)
            how = "frozen from todo.txt"
        ids = [x for x in f.read_text().split() if x]
    print(len(ids))
    print(f"{len(ids)} DTMs, {how}, s3://{key}: {' '.join(ids[:5])}"
          f"{' ...' if len(ids) > 5 else ''}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
