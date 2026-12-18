#!/usr/bin/env bash
# Render the application template without requiring Helm or cluster access.
set -euo pipefail
cd "$(dirname "$0")"
cat infra.yaml
service() {
  echo ---
  sed -e "s|@ROLE@|$1|g" -e "s|@COUNT@|$2|g" -e "s|@ZONE@|$3|g" \
      -e "s|@NEXT@|$4|g" -e "s|@TYPE@|$5|g" -e "s|@NODEPORT@|$6|g" checkout.yaml.in
}
service gateway 1 edge http://orders:8000 NodePort 'nodePort: 30080'
service orders 2 backend http://inventory:8000 ClusterIP ''
service inventory 2 backend '' ClusterIP ''
