"""Raw audio is deleted after transcription unless the meeting retains it."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.enums import MeetingStatus
from app.models.meeting import Meeting
from app.models.workspace import Workspace
from app.services.live_audio import assembled_key, part_key
from app.services.meeting import SqlAlchemyMeetingRepository
from app.services.storage import StorageService
from app.tasks.retention import purge_live_audio
from app.tasks.transcription import process_audio

WORKSPACE = uuid.uuid4()
MEETING = uuid.uuid4()
AUDIO = assembled_key(WORKSPACE, MEETING)
OTHER = assembled_key(WORKSPACE, uuid.uuid4())
IMPORT = f"workspaces/{WORKSPACE}/meetings/{MEETING}/imports/call.mp3"
OTHER_IMPORT = f"workspaces/{WORKSPACE}/meetings/{uuid.uuid4()}/imports/call.mp3"


class FakeBucket:
    def __init__(self) -> None:
        self.keys = {part_key(WORKSPACE, MEETING, 0), part_key(WORKSPACE, MEETING, 1000), AUDIO, OTHER, IMPORT, OTHER_IMPORT}
        self.fail_after: int | None = None

    async def list_object_keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.keys if k.startswith(prefix))

    async def delete_objects(self, keys: list[str]) -> None:
        for count, key in enumerate(keys):
            if self.fail_after is not None and count >= self.fail_after:
                raise ConnectionError("storage went away")
            self.keys.discard(key)  # deleting a missing object is not an error in S3


class FakeSession:
    def __init__(self, meeting: Any) -> None:
        self.meeting = meeting

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def get(self, _model: object, _id: object) -> Any:
        return self.meeting

    async def commit(self) -> None:
        return None

    async def refresh(self, _row: object, **_: object) -> None:
        return None

    async def execute(self, _statement: object) -> None:
        return None

    async def scalar(self, _statement: object) -> None:
        return None

    def add(self, _row: object) -> None:
        return None


class Retried(Exception):
    pass


def make_meeting(retained: bool, status: MeetingStatus = MeetingStatus.TRANSCRIBING) -> SimpleNamespace:
    return SimpleNamespace(id=MEETING, workspace_id=WORKSPACE, raw_audio_retained=retained, status=status, started_at=None, ended_at=None)


@pytest.fixture
def worker_loop() -> Iterator[None]:
    """Tasks use the worker process's event loop; earlier async tests leave none behind."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> FakeBucket:
    fake = FakeBucket()
    monkeypatch.setattr(StorageService, "list_object_keys", lambda _self, prefix: fake.list_object_keys(prefix))
    monkeypatch.setattr(StorageService, "delete_objects", lambda _self, keys: fake.delete_objects(keys))
    return fake


def use_meeting(monkeypatch: pytest.MonkeyPatch, meeting: Any) -> None:
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", lambda: FakeSession(meeting))


def purge() -> dict[str, object]:
    return purge_live_audio.run(str(MEETING), str(WORKSPACE))


@pytest.mark.usefixtures("worker_loop")
def test_purge_deletes_live_and_imported_audio(monkeypatch: pytest.MonkeyPatch, bucket: FakeBucket) -> None:
    use_meeting(monkeypatch, make_meeting(retained=False))

    assert purge() == {"status": "purged", "deleted": 4}
    assert bucket.keys == {OTHER, OTHER_IMPORT}


@pytest.mark.usefixtures("worker_loop")
def test_purge_keeps_retained_audio(monkeypatch: pytest.MonkeyPatch, bucket: FakeBucket) -> None:
    use_meeting(monkeypatch, make_meeting(retained=True))

    assert purge() == {"status": "retained"}
    assert len(bucket.keys) == 6


@pytest.mark.usefixtures("worker_loop")
def test_purge_can_be_retried(monkeypatch: pytest.MonkeyPatch, bucket: FakeBucket) -> None:
    use_meeting(monkeypatch, make_meeting(retained=False))
    monkeypatch.setattr(purge_live_audio, "retry", lambda **_: Retried())

    bucket.fail_after = 1
    with pytest.raises(Retried):
        purge()
    assert len(bucket.keys) == 5  # one object went before the failure

    bucket.fail_after = None
    assert purge() == {"status": "purged", "deleted": 3}
    assert purge() == {"status": "purged", "deleted": 0}
    assert bucket.keys == {OTHER, OTHER_IMPORT}


def run_transcription(monkeypatch: pytest.MonkeyPatch, meeting: Any, *, key: str = AUDIO, fail: bool = False) -> list[tuple[str, str]]:
    async def download(_self: StorageService, _key: str, _path: str) -> None:
        if fail:
            raise ConnectionError("cannot read audio")

    async def nothing(*_: object) -> Any:
        return []

    async def no_speakers(*_: object) -> dict[str, list[object]]:
        return {"segments": []}

    stt = SimpleNamespace(transcribe_batch=nothing)
    diarization = SimpleNamespace(diarize_batch=no_speakers)
    scheduled: list[tuple[str, str]] = []
    use_meeting(monkeypatch, meeting)
    monkeypatch.setattr(StorageService, "download_to_path", download)
    monkeypatch.setattr("app.services.transcription.build_stt_and_diarization", lambda _settings: (stt, diarization))
    monkeypatch.setattr("app.tasks.events.emit", lambda *_a, **_k: None)
    monkeypatch.setattr(purge_live_audio, "delay", lambda *args: scheduled.append(args))
    monkeypatch.setattr(process_audio, "retry", lambda **_: Retried())
    process_audio.run(str(MEETING), str(WORKSPACE), key)
    return scheduled


@pytest.mark.usefixtures("worker_loop")
@pytest.mark.parametrize("key", [AUDIO, IMPORT], ids=["live", "import"])
def test_successful_transcription_schedules_the_purge(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    assert run_transcription(monkeypatch, make_meeting(retained=False), key=key) == [(str(MEETING), str(WORKSPACE))]


@pytest.mark.usefixtures("worker_loop")
@pytest.mark.parametrize("key", [AUDIO, IMPORT], ids=["live", "import"])
def test_transcription_of_retained_audio_schedules_nothing(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    assert run_transcription(monkeypatch, make_meeting(retained=True), key=key) == []


@pytest.mark.usefixtures("worker_loop")
@pytest.mark.parametrize("key", [AUDIO, IMPORT], ids=["live", "import"])
def test_failed_transcription_keeps_the_audio(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    scheduled: list[object] = []
    monkeypatch.setattr(purge_live_audio, "delay", lambda *args: scheduled.append(args))

    with pytest.raises(Retried):
        run_transcription(monkeypatch, make_meeting(retained=False), key=key, fail=True)

    assert scheduled == []


@pytest.mark.usefixtures("worker_loop")
@pytest.mark.parametrize("key", [AUDIO, IMPORT], ids=["live", "import"])
def test_redelivered_transcription_does_not_fail_a_purged_meeting(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    async def missing(_self: StorageService, _key: str) -> bool:
        return False

    meeting = make_meeting(retained=False, status=MeetingStatus.ANALYZING)
    monkeypatch.setattr(StorageService, "object_exists", missing)

    assert run_transcription(monkeypatch, meeting, key=key, fail=True) == []
    assert meeting.status == MeetingStatus.ANALYZING


@pytest.mark.parametrize(("days", "retained"), [(None, False), (30, True)])
async def test_new_meetings_take_the_workspace_policy(days: int | None, retained: bool) -> None:
    class Session:
        async def get(self, model: type, _id: object) -> Any:
            assert model is Workspace
            return SimpleNamespace(raw_audio_retention_days=days)

        def add(self, _row: object) -> None:
            return None

        async def commit(self) -> None:
            return None

        async def refresh(self, _row: object) -> None:
            return None

    meeting = await SqlAlchemyMeetingRepository(Session()).create_meeting(Meeting(workspace_id=WORKSPACE))  # type: ignore[arg-type]

    assert meeting.raw_audio_retained is retained
