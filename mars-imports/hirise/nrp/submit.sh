#!/bin/bash
# Render nrp/job.yaml and submit it to NRP.
#   nrp/submit.sh NAME OFFSET COMPLETIONS [PARALLELISM] [KEEP_COGS]
#   nrp/submit.sh hirise-test 468 1 1 1      # one DTM (v1 index 468), keep its COGs
#   nrp/submit.sh hirise-upd-1 todo [PARALLELISM]   # just the DTMs in todo.txt (update runs)
#   DRY_RUN=1 nrp/submit.sh ...              # print the rendered YAML only
# PARALLELISM defaults to 10: each pod downloads from the HiRISE PDS server, so keep it
# gentle (NRP allows us 20-50).
# Needs: S3_BUCKET in the env, the hirise-s3 Secret in the namespace, and the code tarball
# uploaded by nrp/pack.py.
set -euo pipefail
: "${S3_BUCKET:?set S3_BUCKET}"
if [ "${2:-}" = todo ]; then
  # todo.txt is written by every assembly pass; freeze a copy for this Job (nrp/todo.py)
  n=$(AWS_PROFILE=${AWS_PROFILE:-nrp} ${PYTHON:-/usr/bin/python3} "$(dirname "$0")/todo.py" "$1")
  [ "$n" -gt 0 ] || { echo "todo.txt is empty: nothing to run" >&2; exit 0; }
  export JOB_NAME=$1 INDEX_OFFSET=0 COMPLETIONS=$n PARALLELISM=${3:-10} KEEP_COGS=0
  export TODO_KEY=hirise/todo/$1.txt
else
  export JOB_NAME=$1 INDEX_OFFSET=$2 COMPLETIONS=$3 PARALLELISM=${4:-10} KEEP_COGS=${5:-0}
  export TODO_KEY=
fi
export MAX_FAILED=$(( COMPLETIONS / 20 + 1 ))
NS=${NS:-amnh-openspace-hub}
yaml=$(envsubst '${JOB_NAME} ${INDEX_OFFSET} ${COMPLETIONS} ${PARALLELISM} ${KEEP_COGS} ${MAX_FAILED} ${S3_BUCKET} ${TODO_KEY}' \
       < "$(dirname "$0")/job.yaml")
if [ -n "${DRY_RUN:-}" ]; then echo "$yaml"; exit 0; fi
echo "$yaml" | kubectl apply -n "$NS" -f -
