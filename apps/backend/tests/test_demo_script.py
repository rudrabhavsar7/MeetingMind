"""`make demo-up` must build current code and print only an address that works."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "demo.sh"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    (origin / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, origin / "scripts" / "demo.sh")
    git(origin, "init", "-b", "main")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "first")
    git(tmp_path, "clone", str(origin), str(clone))
    (clone / ".env.demo").write_text("")  # no API keys, so a current checkout stops before Docker
    return clone


def demo_up(checkout: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "scripts/demo.sh", "up"], cwd=checkout, capture_output=True, text=True, timeout=60)


def test_a_stale_checkout_is_refused(checkout: Path) -> None:
    git(checkout.parent / "origin", "commit", "--allow-empty", "-m", "a fix")

    result = demo_up(checkout)

    assert result.returncode == 1
    assert "1 commit(s) behind origin/main" in result.stderr


def test_a_current_checkout_goes_on(checkout: Path) -> None:
    assert "MEETINGMIND_STT_API_KEY" in demo_up(checkout).stderr


# Stand-ins for Docker and curl. Each (re)created tunnel gets the next address; names listed in "dead" are not in DNS.
FAKE_DOCKER = r"""#!/usr/bin/env bash
run() { cat "$STATE/run" 2>/dev/null || echo 0; }
case "$1" in
  ps) [ "$(run)" = 0 ] || echo cid ;;
  inspect) echo 2026-01-01T00:00:00Z ;;
  logs)
    echo "INF |  https://quick-tunnel-number-$(run).trycloudflare.com  |"
    echo "INF Registered tunnel connection connIndex=0" ;;
  compose)
    case "$*" in
      *"config --services") printf '%s\n' api cloudflared ;;
      *--force-recreate*cloudflared) echo $(($(run) + 1)) > "$STATE/run" ;;
      *"up -d cloudflared") [ "$(run)" != 0 ] || echo 1 > "$STATE/run" ;;
    esac ;;
esac
"""
FAKE_CURL = r"""#!/usr/bin/env bash
case "$*" in
  *dns-query*)
    args="$*"; name="${args##*name=}"
    echo "$name" >> "$STATE/lookups"
    if [ -e "$STATE/slow" ] && [ "$(wc -l < "$STATE/lookups")" = "$(cat "$STATE/slow")" ]; then echo '{"Status":3}'; exit; fi
    if grep -qx "${name%%.*}" "$STATE/dead" 2>/dev/null; then echo '{"Status":3}'
    else echo '{"Status":0,"Answer":[{"type":1,"data":"104.16.0.1"}]}'; fi ;;
  *) printf 200 ;;
esac
"""


@pytest.fixture
def demo(checkout: Path, tmp_path: Path) -> Path:
    for name, body in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        tool = tmp_path / "bin" / name
        tool.parent.mkdir(exist_ok=True)
        tool.write_text(body)
        tool.chmod(0o755)
    (checkout / ".env.demo").write_text("MEETINGMIND_STT_API_KEY=x\nMEETINGMIND_LLM_API_KEY=x\nMEETINGMIND_PUBLIC_URL=http://old\n")
    return checkout


def run_demo(demo: Path, command: str, *dead: int, **settings: str) -> subprocess.CompletedProcess[str]:
    state = demo.parent
    (state / "dead").write_text("".join(f"quick-tunnel-number-{n}\n" for n in dead))
    path = f"{state / 'bin'}:{os.environ['PATH']}"
    env = {**os.environ, "PATH": path, "STATE": str(state)}
    env.update({f"DEMO_{name}": "0" for name in ("TUNNEL_WAIT", "DNS_WAIT", "STABLE_SECONDS", "TUNNEL_POLL")})
    env.update(settings)
    env.pop("DEMO_KEYS_FILE", None)
    return subprocess.run(["bash", "scripts/demo.sh", command], cwd=demo, env=env, capture_output=True, text=True, timeout=60)


def test_a_dead_tunnel_is_recreated_and_only_the_working_address_is_printed(demo: Path) -> None:
    result = run_demo(demo, "up", 1)

    assert result.returncode == 0, result.stderr
    assert "https://quick-tunnel-number-2.trycloudflare.com" in result.stdout
    assert "number-1." not in result.stdout + result.stderr
    assert "MEETINGMIND_PUBLIC_URL=https://quick-tunnel-number-2.trycloudflare.com" in (demo / ".env.demo").read_text()


def test_a_connected_tunnel_is_given_time_to_be_published(demo: Path) -> None:
    (demo.parent / "slow").write_text("1")  # not in DNS at the first look

    result = run_demo(demo, "up", DEMO_DNS_WAIT="30")

    assert result.returncode == 0, result.stderr
    assert "attempt 2" not in result.stdout
    assert "https://quick-tunnel-number-1.trycloudflare.com" in result.stdout


def test_one_successful_lookup_is_not_enough(demo: Path) -> None:
    (demo.parent / "slow").write_text("2")  # as seen at 1.1.1.1: there, then "no such name" again

    result = run_demo(demo, "up", DEMO_DNS_WAIT="30", DEMO_STABLE_SECONDS="1")

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("it answers; checking") == 2


def test_demo_url_retries_a_lookup_that_hits_an_old_cache(demo: Path) -> None:
    (demo.parent / "run").write_text("7")
    (demo.parent / "slow").write_text("1")

    assert run_demo(demo, "url").stdout == "https://quick-tunnel-number-7.trycloudflare.com\n"


def test_no_address_is_printed_when_no_tunnel_works(demo: Path) -> None:
    result = run_demo(demo, "up", 1, 2, 3)

    assert result.returncode == 1
    assert "trycloudflare.com" not in result.stdout + result.stderr
    assert "seems to be failing" in result.stderr
    assert "MEETINGMIND_PUBLIC_URL=http://old" in (demo / ".env.demo").read_text()


def test_demo_url_shows_the_running_tunnel_and_says_when_it_changed(demo: Path) -> None:
    (demo.parent / "run").write_text("7")

    result = run_demo(demo, "url")

    assert result.stdout == "https://quick-tunnel-number-7.trycloudflare.com\n"
    assert "this is a new address" in result.stderr
