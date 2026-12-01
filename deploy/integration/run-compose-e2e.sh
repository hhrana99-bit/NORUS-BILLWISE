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
for _ in $(seq 1 60); do
  if curl -sf "$BASE_URL/api/v1/ready" >/dev/null 2>&1; then
    break
  fi
  sleep 5
done

python3 deploy/integration/verify_stack.py --base-url "$BASE_URL" --compose-file "$COMPOSE_FILE"
