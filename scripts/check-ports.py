#!/usr/bin/env python3
"""Report every host port the stack needs that something else already holds.

Docker stops at the first port it cannot bind and leaves the stack half started, so
`make up` checks them all first. Arguments are passed to `docker compose` (e.g. -f).
"""

import json
import socket
import subprocess
import sys

ENV_VARS = {
    ("nginx", 80): "MEETINGMIND_HTTP_PORT",
    ("api", 8000): "MEETINGMIND_DEV_PORT_API",
    ("postgres", 5432): "MEETINGMIND_DEV_PORT_POSTGRES",
    ("redis", 6379): "MEETINGMIND_DEV_PORT_REDIS",
    ("minio", 9000): "MEETINGMIND_DEV_PORT_MINIO",
    ("minio", 9001): "MEETINGMIND_DEV_PORT_MINIO_CONSOLE",
    ("ollama", 11434): "MEETINGMIND_DEV_PORT_OLLAMA",
}


def compose(*args: str) -> str:
    command = ["docker", "compose", *sys.argv[1:], *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def ports_held_by_this_project() -> set[int]:
    """Ports our own running containers publish: re-running `make up` must not flag them."""
    output = compose("ps", "--format", "json").strip()
    if not output:
        return set()
    # Compose prints a JSON array or one object per line, depending on its version.
    containers = json.loads(output) if output.startswith("[") else [json.loads(line) for line in output.splitlines()]
    return {p["PublishedPort"] for c in containers for p in c.get("Publishers") or [] if p.get("PublishedPort")}


def is_listening(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def main() -> int:
    services = json.loads(compose("config", "--format", "json"))["services"]
    ours = ports_held_by_this_project()
    busy = []
    for name, service in sorted(services.items()):
        for mapping in service.get("ports", []):
            port = int(mapping["published"])
            host = mapping.get("host_ip") or "127.0.0.1"
            host = "127.0.0.1" if host == "0.0.0.0" else host
            if port not in ours and is_listening(host, port):
                busy.append((port, name, ENV_VARS.get((name, mapping["target"]), "see docker-compose.yml")))
    if not busy:
        return 0
    print("These host ports are already in use:", file=sys.stderr)
    for port, name, variable in sorted(busy):
        print(f"  {port:<6} {name:<9} change {variable}", file=sys.stderr)
    print("Stop whatever holds them, or set different values in .env.", file=sys.stderr)
    print("If you change MEETINGMIND_HTTP_PORT, update MEETINGMIND_PUBLIC_URL and MEETINGMIND_CORS_ORIGINS too.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
