#!/usr/bin/env bash
# Start the stack and wait until it is healthy. Arguments are passed to `docker compose` (e.g. -f).
#
# `up --wait` fails when a one-off container that nothing depends on exits, even with code 0
# ("container ...-seed-1 exited (0)"). So wait for every other service, then run the seed in the
# foreground, where its real exit code counts.
set -euo pipefail
cd "$(dirname "$0")/.."

./scripts/check-ports.py "$@"

mapfile -t services < <(docker compose "$@" config --services | grep -vx seed)
docker compose "$@" up -d --build --wait --wait-timeout 1800 "${services[@]}"
docker compose "$@" run --rm --build seed
