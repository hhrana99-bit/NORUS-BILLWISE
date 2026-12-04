#!/usr/bin/env bash
set -euo pipefail

# Isolated staging/local Docker Compose E2E verification runner.
# Builds all images, boots PostgreSQL 16 + ClamAV + MinIO + migrations + API +
# deletion worker + Nginx frontend, runs synthetic integration checks, and cleans up.

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
BASE_URL="${BASE_URL:-http://127.0.0.1:8080}"

cleanup() {
  docker compose -f "$COMPOSE_FILE" down -v --remove-orphans || true
}
trap cleanup EXIT

docker compose -f "$COMPOSE_FILE" up -d --build

echo "Waiting for Nginx + Backend readiness at $BASE_URL/api/v1/ready..."
READY=0
for _ in $(seq 1 60); do
  if curl -sf "$BASE_URL/api/v1/ready" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 5
done

if [ "$READY" -ne 1 ]; then
  echo "ERROR: Compose stack did not become ready within 300s." >&2
  docker compose -f "$COMPOSE_FILE" ps >&2 || true
  docker compose -f "$COMPOSE_FILE" logs --tail=50 >&2 || true
  exit 1
fi

python3 deploy/integration/verify_stack.py --base-url "$BASE_URL" --compose-file "$COMPOSE_FILE"
