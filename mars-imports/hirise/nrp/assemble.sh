#!/bin/bash
# Render nrp/assembly.yaml and submit it to NRP. Needs the hirise-assembly PVC (nrp/pvc.yaml).
#   nrp/assemble.sh NAME            # add every finished DTM not yet added, then exit
#   nrp/assemble.sh NAME final      # ... then resolve, overviews, can (once, at the end)
#   DRY_RUN=1 nrp/assemble.sh ...   # print the rendered YAML only
set -euo pipefail
export JOB_NAME=$1 FINAL=$([ "${2:-}" = final ] && echo 1 || echo 0)
: "${S3_BUCKET:?set S3_BUCKET}"
NS=${NS:-amnh-openspace-hub}
yaml=$(envsubst '${JOB_NAME} ${FINAL} ${S3_BUCKET}' < "$(dirname "$0")/assembly.yaml")
if [ -n "${DRY_RUN:-}" ]; then echo "$yaml"; exit 0; fi
echo "$yaml" | kubectl apply -n "$NS" -f -
