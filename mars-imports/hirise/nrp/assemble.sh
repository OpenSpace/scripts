#!/bin/bash
# Render nrp/assembly.yaml and submit it to NRP. Needs the hirise-assembly PVC (nrp/pvc.yaml).
#   nrp/assemble.sh NAME            # add every finished DTM not yet added, then exit
#   nrp/assemble.sh NAME final      # ... then resolve, overviews, can, publish to the share
#   nrp/assemble.sh NAME restore    # update runs: pull MRFs and state back from the share
#   DRY_RUN=1 nrp/assemble.sh ...   # print the rendered YAML only
# final and restore also need the Secrets globus-transfer (service account) and globus-gcp
# (GCP_ENDPOINT_ID, and GCP_SETUP_KEY until the sidecar has registered once); see README.
set -euo pipefail
export JOB_NAME=$1 MODE=${2:-add}
: "${S3_BUCKET:?set S3_BUCKET}"
NS=${NS:-amnh-openspace-hub}
here=$(dirname "$0")
case $MODE in
  add) export INIT_CONTAINERS= GCP_VOLUME= GCP_PATHS= ;;
  final|restore)
    export GCP_PATHS=$([ "$MODE" = restore ] && echo rw/data || echo r/data)
    export INIT_CONTAINERS=$(envsubst '${GCP_PATHS}' < "$here/gcp_sidecar.yaml")
    export GCP_VOLUME='      - name: home
        persistentVolumeClaim: {claimName: globus-home}' ;;
  *) echo "MODE must be add, final or restore" >&2; exit 2 ;;
esac
yaml=$(envsubst '${JOB_NAME} ${MODE} ${S3_BUCKET} ${INIT_CONTAINERS} ${GCP_VOLUME}' < "$here/assembly.yaml")
if [ -n "${DRY_RUN:-}" ]; then echo "$yaml"; exit 0; fi
echo "$yaml" | kubectl apply -n "$NS" -f -
