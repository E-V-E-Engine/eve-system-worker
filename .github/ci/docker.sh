#!/usr/bin/env bash
set -euo pipefail

# Run only on a disposable GitHub runner, never against a developer's database.
[[ "${GITHUB_ACTIONS:-}" == true && ! -e backend/.env && -d .ci-master/backend ]]
export CI_DB_PASSWORD CI_SESSION_SECRET INTERNAL_API_KEY
CI_DB_PASSWORD=$(openssl rand -hex 24)
CI_SESSION_SECRET=$(openssl rand -hex 32)
INTERNAL_API_KEY=$(openssl rand -hex 32)
for value in "$CI_DB_PASSWORD" "$CI_SESSION_SECRET" "$INTERNAL_API_KEY"; do
  echo "::add-mask::$value"
done
cat > backend/.env <<EOF
MASTER_HOST=master
MASTER_PORT=8001
WORKER_HOST=doc-worker
INTERNAL_API_KEY=$INTERNAL_API_KEY
GROQ_API_KEY=unused-ci-placeholder
EOF
compose() {
  docker compose --env-file backend/.env -p eve-worker-ci --profile all \
    -f docker-compose.worker.yml -f .github/ci/compose.yml "$@"
}
cleanup() {
  if [[ $? -ne 0 ]]; then compose logs --tail=60 || true; fi
  compose down --volumes --remove-orphans
}
trap cleanup EXIT
compose config --quiet
compose build doc-worker master
compose up -d db master
curl -fsS --max-time 5 --retry 40 --retry-delay 2 --retry-all-errors http://127.0.0.1:8001/health
workers=(doc-worker coding-worker analysis-worker)
compose up -d --pull never --wait --wait-timeout 150 "${workers[@]}"
auth="X-Internal-Key: $INTERNAL_API_KEY"
for port in 5001 5002 5003; do
  url="http://127.0.0.1:$port/executions/ci-$port"
  [[ $(curl -sS -o /dev/null -w '%{http_code}' "$url") == 401 ]]
  curl -fsS -X POST -H "$auth" "$url/cancel" | jq -e '.status=="cancelled"'
done
# Recreate the containers, keeping the volume. Late deliveries must never call a provider.
compose up -d --pull never --force-recreate --wait --wait-timeout 150 "${workers[@]}"
for port in 5001 5002 5003; do
  payload=$(jq -nc --arg id "ci-$port" '{execution_id:$id,prompt:"cancelled before dispatch"}')
  code=$(curl --max-time 10 -sS -o /dev/null -w '%{http_code}' -H "$auth" \
    -H 'Content-Type: application/json' -d "$payload" "http://127.0.0.1:$port/execute")
  [[ $code == 409 ]] || { echo "Port $port returned $code after cancellation"; exit 1; }
done
