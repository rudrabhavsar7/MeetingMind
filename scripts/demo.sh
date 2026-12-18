#!/usr/bin/env bash
# The public demo: `demo.sh up | down | seed | rotate` (make demo-up / demo-down / demo-seed /
# demo-rotate-password).
#
# Settings and secrets live in .env.demo (created on first run). The API keys can instead come from a
# second file outside the repository: DEMO_KEYS_FILE=~/keys.env make demo-up
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE=.env.demo
PROJECT=meetingmind-demo

value() { # value NAME: the last definition in the keys file or .env.demo
  cat "$ENV_FILE" ${DEMO_KEYS_FILE:+"$DEMO_KEYS_FILE"} 2>/dev/null | sed -n "s/^$1=//p" | tail -1
}

set_value() { # set_value NAME VALUE, in .env.demo
  local tmp
  tmp="$(mktemp "$ENV_FILE.XXXXXX")" # mode 600
  grep -v "^$1=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  mv "$tmp" "$ENV_FILE"
}

new_password() { openssl rand -base64 24 | tr -d '/+=\n' | cut -c1-20; }

compose() {
  docker compose -p "$PROJECT" --env-file "$ENV_FILE" ${DEMO_KEYS_FILE:+--env-file "$DEMO_KEYS_FILE"} \
    -f docker-compose.yml -f docker-compose.demo.yml "$@"
}

create_env() {
  [ -e "$ENV_FILE" ] && return
  ./scripts/init-env.sh "$ENV_FILE"
  set_value MEETINGMIND_SEED_SAMPLE_MEETING false
  set_value MEETINGMIND_SEED_WORKSPACE_NAME "MeetingMind Demo"
  set_value MEETINGMIND_DEMO_VIEWER_EMAIL viewer@meetingmind.local
  set_value MEETINGMIND_DEMO_VIEWER_PASSWORD "$(new_password)"
  set_value MEETINGMIND_DEMO_HTTP_PORT 8088
  set_value MEETINGMIND_PUBLIC_URL http://localhost:8088
  set_value MEETINGMIND_CORS_ORIGINS http://localhost:8088
}

tunnel_url() { # the quick tunnel's newest address, from cloudflared's log
  compose logs --no-color cloudflared 2>/dev/null | grep -oE 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com' | tail -1
}

# The images are built from this checkout, so a checkout that is behind main gives a demo without the newest fixes.
check_current() {
  local behind
  if ! GIT_TERMINAL_PROMPT=0 timeout 30 git fetch --quiet origin main; then
    echo "Could not reach origin: comparing with the last fetched main." >&2
  fi
  behind="$(git rev-list --count HEAD..origin/main)"
  if [ "$behind" != 0 ] && [ -z "${DEMO_ALLOW_STALE:-}" ]; then
    echo "This checkout is $behind commit(s) behind origin/main, so the demo would be built from old code." >&2
    echo "Run 'git pull' first (or DEMO_ALLOW_STALE=1 make demo-up to build it anyway)." >&2
    exit 1
  fi
}

up() {
  check_current
  MEETINGMIND_BUILD_REVISION="$(git rev-parse --short HEAD)"
  [ -z "$(git status --porcelain --untracked-files=no)" ] || MEETINGMIND_BUILD_REVISION+="-modified"
  export MEETINGMIND_BUILD_REVISION
  create_env
  if [ -z "$(value MEETINGMIND_STT_API_KEY)" ] || [ -z "$(value MEETINGMIND_LLM_API_KEY)" ]; then
    echo "Set MEETINGMIND_STT_API_KEY and MEETINGMIND_LLM_API_KEY (your Groq key) in $ENV_FILE, then run 'make demo-up' again." >&2
    exit 1
  fi
  if [ -n "$(value MEETINGMIND_DEMO_TUNNEL_TOKEN)" ]; then
    case "$(value MEETINGMIND_PUBLIC_URL)" in
      https://*) ;;
      *) echo "A named tunnel needs MEETINGMIND_PUBLIC_URL=https://your.domain in $ENV_FILE (and the same in MEETINGMIND_CORS_ORIGINS)." >&2; exit 1 ;;
    esac
    set_value MEETINGMIND_DEMO_TUNNEL_COMMAND "tunnel --no-autoupdate run"
  fi

  # Seed (which closes open sign-up) before the tunnel makes anything reachable.
  local services
  mapfile -t services < <(compose config --services | grep -vxE 'seed|cloudflared')
  compose up -d --build --wait --wait-timeout 1800 "${services[@]}"
  compose run --rm --build seed
  compose up -d cloudflared

  local url
  if [ -n "$(value MEETINGMIND_DEMO_TUNNEL_TOKEN)" ]; then
    url="$(value MEETINGMIND_PUBLIC_URL)"
  else
    echo "Waiting for the tunnel address..."
    url=""
    for _ in $(seq 60); do
      url="$(tunnel_url || true)"
      [ -n "$url" ] && break
      sleep 1
    done
    if [ -z "$url" ]; then
      echo "cloudflared printed no address. See: docker compose -p $PROJECT logs cloudflared" >&2
      exit 1
    fi
    set_value MEETINGMIND_PUBLIC_URL "$url"
    set_value MEETINGMIND_CORS_ORIGINS "$url"
  fi
  # The API needs the public address for live-capture and upload/playback URLs.
  compose up -d --no-deps --wait api worker beat

  echo
  echo "Demo is up:  $url"
  echo "  Built from commit $MEETINGMIND_BUILD_REVISION"
  echo "  Viewer (read-only): $(value MEETINGMIND_DEMO_VIEWER_EMAIL), password in $ENV_FILE as MEETINGMIND_DEMO_VIEWER_PASSWORD"
  echo "  Admin:              $(value MEETINGMIND_SEED_ADMIN_EMAIL), password in $ENV_FILE as MEETINGMIND_SEED_ADMIN_PASSWORD"
  echo "  Extension server:   $url/api/v1"
  echo "A new address can take a minute to resolve. Stop with: make demo-down"
}

rotate() {
  [ -e "$ENV_FILE" ] || { echo "No $ENV_FILE yet: run 'make demo-up' first." >&2; exit 1; }
  set_value MEETINGMIND_DEMO_VIEWER_PASSWORD "$(new_password)"
  compose run --rm seed
  echo "New viewer password is in $ENV_FILE as MEETINGMIND_DEMO_VIEWER_PASSWORD."
}

seed_meetings() {
  [ -e "$ENV_FILE" ] || { echo "No $ENV_FILE yet: run 'make demo-up' first." >&2; exit 1; }
  compose exec -T api python - < scripts/demo_seed.py
}

case "${1:-}" in
  up) up ;;
  down) docker compose -p "$PROJECT" down --remove-orphans ;;
  seed) seed_meetings ;;
  rotate) rotate ;;
  *) echo "usage: $0 up|down|seed|rotate" >&2; exit 2 ;;
esac
