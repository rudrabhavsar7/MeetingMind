#!/usr/bin/env bash
# The public demo: `demo.sh up | down | url | seed | rotate` (make demo-up / demo-down / demo-url /
# demo-seed / demo-rotate-password).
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

cloudflared_id() {
  docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter label=com.docker.compose.service=cloudflared | head -1
}

# The log of the cloudflared run going on now. Each run of a quick tunnel has its own address, so older
# lines (the container restarts by itself after a crash or reboot) would name a dead one.
tunnel_log() {
  local id
  id="$(cloudflared_id)"
  [ -n "$id" ] || return 0
  docker logs --since "$(docker inspect -f '{{.State.StartedAt}}' "$id")" "$id" 2>&1
}

tunnel_url() { # the address of the running tunnel: the fixed one, or what cloudflared was last given
  if [ -n "$(value MEETINGMIND_DEMO_TUNNEL_TOKEN)" ]; then
    value MEETINGMIND_PUBLIC_URL
  else
    tunnel_log | grep -oE 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com' | tail -1 || true
  fi
}

UNPUBLISHED="the name is not in public DNS yet (this can take a few minutes)"

# Why visitors cannot use this address, or nothing (and success) if they can. The name is looked up at
# 1.1.1.1 only: asking the system resolver too early makes it, and the router, remember "no such name".
tunnel_problem() { # tunnel_problem URL
  local url="$1" host answer ip code
  [ -n "$url" ] || { echo "cloudflared has no address yet"; return 1; }
  grep -q 'Registered tunnel connection' <<<"$(tunnel_log)" || { echo "cloudflared has not registered a connection"; return 1; }
  host="${url#https://}"
  host="${host%%/*}"
  answer="$(curl -s -m 10 -H 'accept: application/dns-json' "https://1.1.1.1/dns-query?name=$host&type=A")" ||
    { echo "cannot reach 1.1.1.1 to look up the name"; return 1; }
  ip="$(grep -oE '"data":"[0-9]+(\.[0-9]+){3}"' <<<"$answer" | head -1 | cut -d'"' -f4)" || true
  [ -n "$ip" ] || { echo "$UNPUBLISHED"; return 1; }
  code="$(curl -s -m 15 -o /dev/null -w '%{http_code}' --resolve "$host:443:$ip" "$url/nginx-health")" || true
  [ "$code" = 200 ] || { echo "HTTPS through the tunnel answered ${code:-nothing}"; return 1; }
}

# Sets URL once it works; on timeout sets PROBLEM. A tunnel that has not connected after 2 minutes is
# given up. A connected one is only waiting to be published, which has taken over 3 minutes: a new tunnel
# would start that wait again, so it gets 6.
# One success is not enough: while a name is being published, some of a resolver's caches still say "no such
# name" (for up to 60 s, the zone's negative TTL). So the checks must keep passing for that long.
wait_for_tunnel() {
  local start=$SECONDS good_since="" limit last=""
  while true; do
    URL="$(tunnel_url)"
    if PROBLEM="$(tunnel_problem "$URL")"; then
      [ -n "$good_since" ] || { good_since=$SECONDS; echo "  it answers; checking that it stays so..."; }
      [ $((SECONDS - good_since)) -lt "${DEMO_STABLE_SECONDS:-60}" ] || return 0
    else
      good_since=""
      [ "$PROBLEM" = "$last" ] || echo "  waiting: $PROBLEM"
      last="$PROBLEM"
      limit="${DEMO_TUNNEL_WAIT:-120}"
      [ "$PROBLEM" != "$UNPUBLISHED" ] || limit="${DEMO_DNS_WAIT:-360}"
      [ $((SECONDS - start)) -lt "$limit" ] || return 1
    fi
    sleep "${DEMO_TUNNEL_POLL:-5}"
  done
}

connect_tunnel() {
  local attempt attempts="${DEMO_TUNNEL_ATTEMPTS:-3}" port
  compose up -d cloudflared
  for attempt in $(seq "$attempts"); do
    echo "Checking the tunnel (attempt $attempt of $attempts)..."
    if wait_for_tunnel; then return 0; fi
    [ "$attempt" = "$attempts" ] || compose up -d --force-recreate --no-deps cloudflared
  done

  echo >&2
  echo "No working public address after $attempts attempts. Last problem: $PROBLEM." >&2
  port="$(value MEETINGMIND_DEMO_HTTP_PORT)"
  if [ "$(curl -s -m 10 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${port:-8088}/nginx-health")" = 200 ]; then
    echo "The demo answers on this machine, so Cloudflare's tunnel service, or this network's route to it, seems to be failing." >&2
    echo "Try again later or on another network (a phone hotspot). See 05-devops/RUNBOOK.md, \"Public demo\"." >&2
  else
    echo "The demo does not answer on this machine either: check 'docker compose -p $PROJECT ps'." >&2
  fi
  tunnel_log | grep ' ERR ' | tail -5 >&2 || true
  exit 1
}

show_url() {
  [ -n "$(cloudflared_id)" ] || { echo "The demo's tunnel is not running. Start it with 'make demo-up'." >&2; exit 1; }
  local url problem try
  url="$(tunnel_url)"
  for try in $(seq 6); do # one lookup can hit a resolver cache that is out of date
    problem="$(tunnel_problem "$url")" && break
    [ "$try" = 6 ] || sleep "${DEMO_TUNNEL_POLL:-5}"
  done
  if [ -n "$problem" ]; then
    echo "The tunnel is not usable: $problem. Run 'make demo-up'." >&2
    exit 1
  fi
  echo "$url"
  if [ "$url" != "$(value MEETINGMIND_PUBLIC_URL)" ]; then
    echo "The tunnel restarted, so this is a new address. Run 'make demo-up' to give it to the API: uploads, playback and the extension need it." >&2
  fi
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
    TUNNEL_TOKEN="$(value MEETINGMIND_DEMO_TUNNEL_TOKEN)"
    export TUNNEL_TOKEN
  else
    unset TUNNEL_TOKEN # a quick tunnel takes none
  fi

  # Seed (which closes open sign-up) before the tunnel makes anything reachable.
  local services
  mapfile -t services < <(compose config --services | grep -vxE 'seed|cloudflared')
  compose up -d --build --wait --wait-timeout 1800 "${services[@]}"
  compose run --rm --build seed
  connect_tunnel
  local url="$URL"
  if [ -z "$(value MEETINGMIND_DEMO_TUNNEL_TOKEN)" ]; then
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
  url) show_url ;;
  seed) seed_meetings ;;
  rotate) rotate ;;
  *) echo "usage: $0 up|down|url|seed|rotate" >&2; exit 2 ;;
esac
