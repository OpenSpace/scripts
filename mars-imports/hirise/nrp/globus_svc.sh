#!/bin/bash
# Run globus-cli as the HiRISE service account, with the credentials from the k8s Secret
# globus-transfer (never written to disk or printed). Examples:
#   nrp/globus_svc.sh whoami
#   nrp/globus_svc.sh gcp create mapped hirise-nrp-svc     # the pod's endpoint, owned by it
#   nrp/globus_svc.sh endpoint delete ENDPOINT_ID
set -euo pipefail
NS=${NS:-amnh-openspace-hub}
GLOBUS=${GLOBUS:-$HOME/.local/bin/globus}
get() { kubectl -n "$NS" get secret globus-transfer -o "jsonpath={.data.$1}" | base64 -d; }
GLOBUS_CLI_CLIENT_ID=$(get GLOBUS_CLIENT_ID) GLOBUS_CLI_CLIENT_SECRET=$(get GLOBUS_CLIENT_SECRET) \
  exec "$GLOBUS" "$@"
