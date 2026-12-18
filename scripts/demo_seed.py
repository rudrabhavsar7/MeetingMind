"""Fill the demo workspace with real meetings from public-domain audio (``make demo-seed``).

Runs inside the demo's API container, so it needs nothing on the host. Each recording is downloaded from
its publisher, cut to the excerpt, imported through the API and processed by the normal pipeline: every
transcript, summary and action item is generated, none is written here. Safe to run again.

Sources and licence basis: 06-testing/demo-content.md.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
from app.cli.seed import SAMPLE_TITLE
from app.core.config import get_settings
from app.services.storage import StorageService

API = "http://localhost:8000/api/v1"
SOURCE = "https://fraser.stlouisfed.org/files/docs/publications/ccacmeetings"

# (title, file, start second, length in seconds or None for the rest)
MEETINGS: list[tuple[str, str, int, int | None]] = [
    ("Coinage Advisory Committee: annual report, 19 Oct 2021", "ccac20211019audio.mp3", 4, None),
    ("Coinage Advisory Committee: design vote, 15 Feb 2022 (excerpt)", "ccac20220215audio.mp3", 4866, None),
]
TIMEOUT_SECONDS = 900


def excerpt(name: str, start: int, length: int | None, folder: Path) -> Path:
    source, cut = folder / name, folder / f"cut-{name}"
    with httpx.stream("GET", f"{SOURCE}/{name}", timeout=600, follow_redirects=True) as response:
        response.raise_for_status()
        with source.open("wb") as out:
            for block in response.iter_bytes():
                out.write(block)
    command = ["ffmpeg", "-v", "error", "-ss", str(start), "-i", str(source)]
    command += ["-t", str(length)] if length else []
    subprocess.run([*command, "-ac", "1", "-b:a", "64k", str(cut)], check=True)
    return cut


def sign_in(http: httpx.Client) -> str:
    settings = get_settings()
    assert settings.seed_admin_email and settings.seed_admin_password
    response = http.post(
        f"{API}/auth/login",
        json={"email": settings.seed_admin_email, "password": settings.seed_admin_password.get_secret_value()},
    )
    response.raise_for_status()
    data = response.json()["data"]
    http.headers["Authorization"] = f"Bearer {data['access_token']}"
    return f"{API}/workspaces/{data['user']['workspaces'][0]['id']}/meetings"


def import_meeting(http: httpx.Client, meetings: str, title: str, audio: Path) -> str:
    request = {"title": title, "filename": audio.name, "mime_type": "audio/mpeg", "file_size_bytes": audio.stat().st_size}
    response = http.post(f"{meetings}/import/presigned-url", json=request)
    if response.status_code != 201:
        sys.exit(f"Could not start the import: {response.status_code} {response.json().get('detail')}")
    upload = response.json()["data"]
    # The signed URL names the public address; from inside the stack, write to storage directly.
    asyncio.run(StorageService(get_settings()).put_object_bytes(upload["object_key"], audio.read_bytes(), "audio/mpeg"))
    body = {"meeting_id": upload["meeting_id"], "object_key": upload["object_key"]}
    http.post(f"{meetings}/import-complete", json=body).raise_for_status()
    return str(upload["meeting_id"])


def wait(http: httpx.Client, meetings: str, meeting_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while True:
        meeting: dict[str, Any] = http.get(f"{meetings}/{meeting_id}").json()["data"]
        if meeting["status"] in ("completed", "failed") or time.monotonic() > deadline:
            return meeting
        time.sleep(3)


def main() -> None:
    failed = False
    with httpx.Client(timeout=120) as http, tempfile.TemporaryDirectory() as folder:
        meetings = sign_in(http)
        existing = {m["title"]: m for m in http.get(meetings, params={"limit": 100}).json()["data"]}
        for title, name, start, length in MEETINGS:
            found = existing.get(title)
            if found and found["status"] != "failed":
                print(f"already there: {title} ({found['status']})", flush=True)
                continue
            if found:
                http.delete(f"{meetings}/{found['id']}").raise_for_status()
            print(f"importing: {title}", flush=True)
            started = time.monotonic()
            meeting_id = import_meeting(http, meetings, title, excerpt(name, start, length, Path(folder)))
            sign_in(http)  # processing can outlast the access token
            meeting = wait(http, meetings, meeting_id)
            actions = len(http.get(f"{meetings}/{meeting_id}/action-items").json()["data"])
            decisions = len(http.get(f"{meetings}/{meeting_id}/decisions").json()["data"])
            print(f"  {meeting['status']} in {time.monotonic() - started:.0f} s: {decisions} decisions, {actions} action items", flush=True)
            failed |= meeting["status"] != "completed"

        # The hand-written sample an earlier demo-up may have created. Real meetings replace it.
        if sample := existing.get(SAMPLE_TITLE):
            http.delete(f"{meetings}/{sample['id']}").raise_for_status()
            print(f"removed: {SAMPLE_TITLE}")
    if failed:
        sys.exit("Some meetings did not complete. Run 'make demo-seed' again, or see the worker's log.")


main()
