#!/usr/bin/env bash
# Preflight vm.max_map_count, then start the pinned RAGFlow v1.0.0 stack.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE="$ROOT/docker/ragflow/docker-compose.ragflow.yml"
ENV_FILE="$ROOT/docker/ragflow/.env"

if [[ ! -f "$ROOT/docker/ragflow/upstream/docker/docker-compose.yml" || ! -f "$ENV_FILE" ]]; then
  "$ROOT/scripts/prepare_ragflow_stack.sh"
fi

# Keep the checkout's env_file: .env identical to the merged env Compose interpolates.
cp "$ENV_FILE" "$ROOT/docker/ragflow/upstream/docker/.env"

# RAGFlow joins the API network. Create it here when the API stack has not
# been started yet; `docker compose up` for the API adopts the same name.
if ! docker network inspect chatbot >/dev/null 2>&1; then
  docker network create \
    --label com.docker.compose.network=chatbot \
    --label com.docker.compose.project=audit-ragflow \
    chatbot
fi

"$ROOT/scripts/preflight_ragflow.sh" "$ENV_FILE"

docker compose --env-file "$ENV_FILE" -f "$COMPOSE" up -d
echo "RAGFlow UI:  http://localhost:$(grep -E '^SVR_WEB_HTTP_PORT=' "$ENV_FILE" | tail -n 1 | cut -d= -f2-)"
echo "RAGFlow API: http://localhost:$(grep -E '^SVR_HTTP_PORT=' "$ENV_FILE" | tail -n 1 | cut -d= -f2-)"
