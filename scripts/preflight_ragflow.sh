#!/usr/bin/env bash
# Refuse to start the Elasticsearch document engine when vm.max_map_count is too low.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${1:-$ROOT/docker/ragflow/.env}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE"
  echo "Run ./scripts/prepare_ragflow_stack.sh first."
  exit 1
fi

raw_engine="$(grep -E '^[[:space:]]*DOC_ENGINE=' "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true)"
raw_engine="${raw_engine%\"}"
raw_engine="${raw_engine#\"}"
raw_engine="${raw_engine%\'}"
raw_engine="${raw_engine#\'}"
# Keep a concrete value. Upstream writes DOC_ENGINE=${DOC_ENGINE:-elasticsearch}.
if [[ -z "$raw_engine" || "$raw_engine" == *'$'* ]]; then
  engine="${DOC_ENGINE:-elasticsearch}"
else
  engine="$raw_engine"
fi

echo "RAGFlow document engine: $engine"

case "$engine" in
  elasticsearch|opensearch)
    if ! current="$(sysctl -n vm.max_map_count 2>/dev/null)"; then
      echo "Could not read vm.max_map_count. On Linux run: sysctl vm.max_map_count"
      exit 1
    fi
    echo "vm.max_map_count=$current"
    if [[ "$current" -lt 262144 ]]; then
      echo "Elasticsearch requires vm.max_map_count >= 262144."
      echo "Apply it for this boot:  sudo sysctl -w vm.max_map_count=262144"
      echo "Keep it across reboots:   echo vm.max_map_count=262144 | sudo tee -a /etc/sysctl.conf"
      exit 1
    fi
    echo "vm.max_map_count check passed."
    ;;
  infinity)
    echo "Infinity does not need vm.max_map_count >= 262144. Skipping that check."
    ;;
  *)
    echo "No vm.max_map_count check for DOC_ENGINE=$engine."
    ;;
esac
