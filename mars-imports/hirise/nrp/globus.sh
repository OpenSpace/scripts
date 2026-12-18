#!/bin/bash
# Render nrp/globus.yaml and submit it: a Globus Connect Personal pod serving /data.
#   nrp/globus.sh NAME test     # /data = scratch with a few S3 objects copied into /data/test
#   nrp/globus.sh NAME          # /data = the hirise-assembly PVC (stop the assembly Job first)
#   DRY_RUN=1 nrp/globus.sh ... # print the rendered YAML only
# First run, once, on a machine with globus-cli (globus login as the user):
#   globus gcp create mapped hirise-nrp      # prints the endpoint id and a setup key
#   kubectl -n amnh-openspace-hub create secret generic globus-gcp --from-literal=GCP_SETUP_KEY=...
# Then send files from the pod to the share, for example:
#   globus transfer --sync-level checksum --verify-checksum --label hirise \
#     HIRISE_NRP_ID:/data/hirise/mrf/ SHARE_ID:/Mars/HiRISE-LS-V2/
set -euo pipefail
export JOB_NAME=$1
if [ "${2:-}" = test ]; then
  export DATA_VOLUME='emptyDir: {sizeLimit: 4Gi}'
  export TEST_KEYS=${TEST_KEYS:-"amnh-hirise/hirise/cog/DTEEC_032206_1675_031850_1675_A01/DTEEC_032206_1675_031850_1675_A01_dem.tif amnh-hirise/hirise/cog/DTEEC_032206_1675_031850_1675_A01/DTEEC_032206_1675_031850_1675_A01_ortho.tif"}
else
  export DATA_VOLUME='persistentVolumeClaim: {claimName: hirise-assembly}'
  export TEST_KEYS=
fi
NS=${NS:-amnh-openspace-hub}
yaml=$(envsubst '${JOB_NAME} ${DATA_VOLUME} ${TEST_KEYS}' < "$(dirname "$0")/globus.yaml")
if [ -n "${DRY_RUN:-}" ]; then echo "$yaml"; exit 0; fi
echo "$yaml" | kubectl apply -n "$NS" -f -
