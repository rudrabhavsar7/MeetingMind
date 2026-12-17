"""The model download step must not need the internet once the models are cached."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "ollama-init.sh"

# Stands in for the Ollama client: `list` prints the cache, `pull` adds to it unless offline.
FAKE_OLLAMA = """#!/bin/sh
case "$1" in
  list) [ -z "${UNREACHABLE:-}" ] || exit 1; echo "NAME ID SIZE MODIFIED"; cat "$CACHE" ;;
  pull)
    echo "$2" >> "$PULLS"
    [ -z "${OFFLINE:-}" ] || exit 1
    case "$2" in *:*) echo "$2 id" >> "$CACHE" ;; *) echo "$2:latest id" >> "$CACHE" ;; esac ;;
esac
"""


def init(tmp_path: Path, cached: list[str], **env: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    fake = tmp_path / "ollama"
    fake.write_text(FAKE_OLLAMA)
    fake.chmod(0o755)
    (tmp_path / "cache").write_text("".join(f"{name} id\n" for name in cached))
    (tmp_path / "pulls").write_text("")
    values = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "CACHE": str(tmp_path / "cache"),
        "PULLS": str(tmp_path / "pulls"),
        "LLM_MODEL": "llama3.2:1b",
        "EMBEDDING_MODEL": "nomic-embed-text",
    } | env
    done = subprocess.run(["sh", str(SCRIPT)], env=values, capture_output=True, text=True, timeout=30)
    return done, (tmp_path / "pulls").read_text().split()


def test_cached_models_are_not_pulled(tmp_path: Path) -> None:
    done, pulls = init(tmp_path, ["llama3.2:1b", "nomic-embed-text:latest"], OFFLINE="1")

    assert done.returncode == 0 and pulls == []


def test_only_the_missing_model_is_pulled(tmp_path: Path) -> None:
    done, pulls = init(tmp_path, ["llama3.2:1b"])

    assert done.returncode == 0 and pulls == ["nomic-embed-text"]


def test_a_missing_model_that_cannot_be_pulled_fails(tmp_path: Path) -> None:
    done, _ = init(tmp_path, ["llama3.2:3b"], OFFLINE="1")  # another tag does not count

    assert done.returncode == 1
    assert "llama3.2:1b is not downloaded" in done.stderr


def test_nothing_is_pulled_when_neither_provider_is_ollama(tmp_path: Path) -> None:
    done, pulls = init(tmp_path, [], OFFLINE="1", LLM_PROVIDER="openai", EMBEDDING_PROVIDER="openai")

    assert done.returncode == 0 and pulls == []


def test_only_the_ollama_provider_needs_its_model(tmp_path: Path) -> None:
    done, pulls = init(tmp_path, [], LLM_PROVIDER="openai")

    assert done.returncode == 0 and pulls == ["nomic-embed-text"]


def test_an_unreachable_server_is_reported_as_such(tmp_path: Path) -> None:
    done, pulls = init(tmp_path, ["llama3.2:1b"], UNREACHABLE="1")

    assert done.returncode == 1 and pulls == []
    assert "cannot reach the Ollama server" in done.stderr
