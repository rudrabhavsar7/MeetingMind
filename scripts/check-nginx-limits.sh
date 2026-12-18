#!/usr/bin/env bash
# Run nginx/default.conf against a stub API and check which routes the credential rate limit covers.
set -euo pipefail
cd "$(dirname "$0")/.."
name="mm-nginx-check-$$"
stub="$(mktemp)"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -f "$stub"' EXIT

# The upstreams `api` and `frontend` resolve to this same nginx, on the ports they would use.
cat > "$stub" <<'CONF'
server { listen 8000; location / { return 200 "api\n"; } }
server { listen 3000; location / { return 200 "web\n"; } }
CONF
chmod 644 "$stub"
docker network create "$name" >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; docker network rm "$name" >/dev/null 2>&1 || true; rm -f "$stub"' EXIT
docker run -d --name "$name" --network "$name" --network-alias api --network-alias frontend \
  -v "$PWD/nginx/default.conf:/etc/nginx/conf.d/default.conf:ro" -v "$stub:/etc/nginx/conf.d/stub.conf:ro" \
  nginx:1.27-alpine >/dev/null
for _ in $(seq 30); do docker exec "$name" wget -qO- http://127.0.0.1/api/v1/health >/dev/null 2>&1 && break; sleep 1; done

statuses() { # statuses PATH: the status codes of 10 quick requests
  docker exec "$name" sh -c "for i in \$(seq 10); do wget -S -qO /dev/null http://127.0.0.1$1 2>&1 | awk '/HTTP\//{print \$2; exit}'; done" | tr '\n' ' '
}

failed=0
expect() { # expect PATH PATTERN DESCRIPTION
  local got
  got="$(statuses "$1")"
  if [[ $got =~ $2 ]]; then echo "ok    $1 $3 [$got]"; else echo "FAIL  $1 should be $3, got [$got]"; failed=1; fi
  sleep 1
}

expect /api/v1/auth/login '^(200 ){6}(429 ){4}$' "limited after 6"
sleep 61
expect /api/v1/auth/password/forgot '^(200 ){6}(429 ){4}$' "limited after 6"
expect /api/v1/auth/refresh '^(200 ){10}$' "not limited"
expect /api/v1/auth/me '^(200 ){10}$' "not limited"
exit "$failed"
