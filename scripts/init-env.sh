#!/usr/bin/env bash
# Create .env (or the file named as the first argument) from .env.example with freshly generated secrets.
# Never overwrites an existing file.
# Every __GENERATE_*__ placeholder gets its own independent random value.
set -euo pipefail
cd "$(dirname "$0")/.."
target="${1:-.env}"

if [ -e "$target" ]; then
  echo "$target already exists; leaving it untouched."
  exit 0
fi
command -v openssl >/dev/null || { echo "openssl is required to generate secrets" >&2; exit 1; }

admin_password=""
umask 077
tmp="$(mktemp .env.XXXXXX)"
trap 'rm -f "$tmp"' EXIT

while IFS= read -r line || [ -n "$line" ]; do
  while [[ $line == *__GENERATE_HEX8__* ]]; do line="${line/__GENERATE_HEX8__/$(openssl rand -hex 8)}"; done
  while [[ $line == *__GENERATE_HEX24__* ]]; do line="${line/__GENERATE_HEX24__/$(openssl rand -hex 24)}"; done
  while [[ $line == *__GENERATE_HEX32__* ]]; do line="${line/__GENERATE_HEX32__/$(openssl rand -hex 32)}"; done
  if [[ $line == *__GENERATE_PASSWORD__* ]]; then
    admin_password="$(openssl rand -base64 24 | tr -d '/+=\n' | cut -c1-20)"
    line="${line/__GENERATE_PASSWORD__/$admin_password}"
  fi
  printf '%s\n' "$line"
done < .env.example > "$tmp"

mv "$tmp" "$target"
trap - EXIT
chmod 600 "$target"

if [ "$target" != .env ]; then
  echo "Created $target with generated secrets (mode 600; it is gitignored)."
  exit 0
fi

echo "Created .env with generated secrets (mode 600; it is gitignored)."
if [ -n "$admin_password" ]; then
  echo
  echo "  Console login:  admin@meetingmind.local"
  echo "  Password:       ${admin_password}"
  echo "  (kept in .env as MEETINGMIND_SEED_ADMIN_PASSWORD)"
fi
