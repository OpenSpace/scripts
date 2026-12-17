#!/bin/bash
# Render nrp/job.yaml and submit it to NRP.
#   nrp/submit.sh NAME OFFSET COMPLETIONS [PARALLELISM] [KEEP_COGS]
#   nrp/submit.sh hirise-test 468 1 1 1      # one DTM (v1 index 468), keep its COGs
#   DRY_RUN=1 nrp/submit.sh ...              # print the rendered YAML only
# PARALLELISM defaults to 10: each pod downloads from the HiRISE PDS server, so keep it
# gentle (NRP allows us 20-50).
# Needs: S3_BUCKET in the env, the hirise-s3 Secret in the namespace, and the code tarball
# uploaded by nrp/pack.py.
set -euo pipefail
export JOB_NAME=$1 INDEX_OFFSET=$2 COMPLETIONS=$3 PARALLELISM=${4:-10} KEEP_COGS=${5:-0}
export MAX_FAILED=$(( COMPLETIONS / 20 + 1 ))
: "${S3_BUCKET:?set S3_BUCKET}"
NS=${NS:-amnh-openspace-hub}
yaml=$(envsubst '${JOB_NAME} ${INDEX_OFFSET} ${COMPLETIONS} ${PARALLELISM} ${KEEP_COGS} ${MAX_FAILED} ${S3_BUCKET}' \
       < "$(dirname "$0")/job.yaml")
if [ -n "${DRY_RUN:-}" ]; then echo "$yaml"; exit 0; fi
echo "$yaml" | kubectl apply -n "$NS" -f -
