#!/bin/bash
# After a publish is on the share and tested: free everything on NRP.
#   S3_BUCKET=... nrp/cleanup.sh            # show what would go
#   S3_BUCKET=... CONFIRM=yes nrp/cleanup.sh
# Deletes s3://$S3_BUCKET/hirise/ (packages, sidecars, markers, todo lists, code), the PVCs
# hirise-assembly and globus-home, the pod's GCP endpoint and the Secret globus-gcp.
# Keeps the Secrets hirise-s3 and globus-transfer (the service account) for the next update,
# which starts with a new GCP endpoint (README, "Updates").
# Refuses unless /Mars/HiRISE-assembly-state/published.json is on the share and no HiRISE
# Job is running.
set -euo pipefail
: "${S3_BUCKET:?set S3_BUCKET}"
NS=${NS:-amnh-openspace-hub}
here=$(dirname "$0")
SHARE=802c32e2-5831-11ea-971b-021304b0cca7

echo "share state:"
"$here/globus_svc.sh" ls -l "$SHARE:/Mars/HiRISE-assembly-state/" | grep -q published.json \
  || { echo "published.json not on the share: publish first (nrp/assemble.sh NAME final)" >&2; exit 1; }
for d in /Mars/HiRISE-LS-V2/ /Mars/HiRISE-LS-DEM-V2/ /Mars/HiRISE-assembly-state/; do
  "$here/globus_svc.sh" ls -l "$SHARE:$d"
done
active=$(kubectl -n "$NS" get jobs -l 'app in (hirise-per-dtm,hirise-assembly,hirise-globus)' \
         -o jsonpath='{range .items[?(@.status.active)]}{.metadata.name} {end}')
[ -z "$active" ] || { echo "Jobs still running: $active" >&2; exit 1; }

gcp=$(kubectl -n "$NS" get secret globus-gcp -o jsonpath='{.data.GCP_ENDPOINT_ID}' 2>/dev/null | base64 -d || true)
echo
echo "to delete: s3://$S3_BUCKET/hirise/, PVCs hirise-assembly globus-home, GCP endpoint ${gcp:-(none)}, Secret globus-gcp"
[ "${CONFIRM:-}" = yes ] || { echo "dry run: rerun with CONFIRM=yes"; exit 0; }

AWS_PROFILE=${AWS_PROFILE:-nrp} ${PYTHON:-/usr/bin/python3} - "$here" <<'EOF'
import os, sys
sys.path.insert(0, sys.argv[1])
import s3
from osgeo import gdal
s3.configure(inside=False)
root = f"/vsis3/{os.environ['S3_BUCKET']}/hirise"
n = len(gdal.ReadDirRecursive(root) or [])
assert gdal.RmdirRecursive(root) == 0, f"could not delete {root}"
print(f"deleted {n} S3 entries under {root}")
EOF
kubectl -n "$NS" delete pvc hirise-assembly globus-home --ignore-not-found
[ -z "$gcp" ] || "$here/globus_svc.sh" endpoint delete "$gcp"
kubectl -n "$NS" delete secret globus-gcp --ignore-not-found
echo "NRP is clear."
