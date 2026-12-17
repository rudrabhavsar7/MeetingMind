#!/bin/sh
# One-shot: make sure the configured Ollama models are downloaded. The worker waits for this to
# succeed, so it must not need the internet when the models are already in the volume.
# A cached model is never re-pulled; to update one: docker compose exec ollama ollama pull <model>
set -eu

models=""
[ "${LLM_PROVIDER:-ollama}" = ollama ] && models="$LLM_MODEL"
[ "${EMBEDDING_PROVIDER:-ollama}" = ollama ] && models="$models $EMBEDDING_MODEL"
if [ -z "$models" ]; then
  echo "Neither provider is Ollama; no models to download."
  exit 0
fi

if ! ollama list >/dev/null; then
  echo "ERROR: cannot reach the Ollama server, so the cached models cannot be checked." >&2
  exit 1
fi

cached() {
  name=$1
  case $name in *:*) ;; *) name="$name:latest" ;; esac
  ollama list | awk 'NR > 1 { print $1 }' | grep -qxF "$name"
}

status=0
for model in $models; do
  if cached "$model"; then
    echo "$model is already downloaded."
  elif ollama pull "$model"; then
    echo "$model downloaded."
  elif cached "$model"; then
    echo "WARNING: pulling $model failed, but it is in the volume; continuing with it." >&2
  else
    echo "ERROR: $model is not downloaded and pulling it failed." >&2
    status=1
  fi
done
exit "$status"
