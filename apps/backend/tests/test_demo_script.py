"""`make demo-up` must not build the demo from a checkout that is behind main."""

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
