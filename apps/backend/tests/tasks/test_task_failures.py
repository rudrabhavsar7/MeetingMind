"""Transient errors are retried quietly; a final failure is recorded and announced once."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.models import Meeting, TranscriptSegment
from app.models.enums import MeetingStatus
from app.services.storage import ObjectNotFoundError, StorageError, StorageService
from app.tasks import events
from app.tasks.embedding import build_embeddings
from app.tasks.summarization import generate_summary
from app.tasks.transcription import process_audio
from tests.database import Database


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    published: list[str] = []
    monkeypatch.setattr(events, "publish_pipeline_event_sync", lambda _url, _id, kind, **_: published.append(kind))
    return published


def read(db: Database, meeting: Meeting) -> Meeting:
    async def _get(session: Any) -> Meeting:
        return await session.get(Meeting, meeting.id)

    return db.run(_get)


def run(task: Any, meeting: Meeting, *extra: str) -> Any:
    return task.apply(args=(str(meeting.id), str(meeting.workspace_id), *extra)).result


def downloads(monkeypatch: pytest.MonkeyPatch, errors: list[Exception]) -> list[int]:
    calls: list[int] = []

    async def download(self: StorageService, key: str, destination: str) -> None:
        calls.append(1)
        if errors:
            raise errors.pop(0)

    monkeypatch.setattr(StorageService, "download_to_path", download)
    return calls


def test_a_transient_error_is_retried_without_failing_the_meeting(db: Database, sent: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    calls = downloads(monkeypatch, [StorageError("down"), StorageError("down")])
    meeting = db.add_meeting()

    run(process_audio, meeting, "imports/clip.wav")

    assert len(calls) == 3
    assert "meeting_failed" not in sent
    assert read(db, meeting).status == MeetingStatus.ANALYZING
    assert read(db, meeting).last_error_code is None


def test_a_missing_object_fails_at_once(db: Database, sent: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    calls = downloads(monkeypatch, [ObjectNotFoundError("gone")])
    meeting = db.add_meeting()

    run(process_audio, meeting, "imports/clip.wav")

    assert len(calls) == 1
    assert sent.count("meeting_failed") == 1
    assert read(db, meeting).status == MeetingStatus.FAILED
    assert read(db, meeting).last_error_code == "TRANSCRIPTION_FAILED"


def test_retries_that_run_out_fail_the_meeting_once(db: Database, sent: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    calls = downloads(monkeypatch, [StorageError("down") for _ in range(20)])
    meeting = db.add_meeting()

    run(process_audio, meeting, "imports/clip.wav")

    assert len(calls) == 1 + process_audio.max_retries
    assert sent.count("meeting_failed") == 1
    assert read(db, meeting).status == MeetingStatus.FAILED


def test_a_meeting_is_completed_only_once_it_is_searchable(db: Database, sent: list[str]) -> None:
    meeting = db.add_meeting(status=MeetingStatus.ANALYZING)

    async def add_segment(session: Any) -> None:
        session.add(
            TranscriptSegment(
                workspace_id=meeting.workspace_id,
                meeting_id=meeting.id,
                text="hello",
                start_time=0,
                end_time=1,
                speaker_label="S",
                sequence_number=0,
                client_instance_id=uuid.uuid4(),
            )
        )

    db.run(add_segment)
    run(generate_summary, meeting)
    assert read(db, meeting).status == MeetingStatus.ANALYZING

    run(build_embeddings, meeting)
    assert read(db, meeting).status == MeetingStatus.COMPLETED


def test_a_meeting_with_nothing_to_search_fails_with_a_reason(db: Database, sent: list[str]) -> None:
    meeting = db.add_meeting(status=MeetingStatus.ANALYZING)

    run(build_embeddings, meeting)

    assert read(db, meeting).status == MeetingStatus.FAILED
    assert read(db, meeting).last_error_code == "EMPTY_TRANSCRIPT"
    assert "meeting_completed" not in sent


def test_silence_is_not_summarised(db: Database, sent: list[str]) -> None:
    meeting = db.add_meeting(status=MeetingStatus.ANALYZING)

    run(generate_summary, meeting)

    assert read(db, meeting).status == MeetingStatus.FAILED
    assert read(db, meeting).last_error_code == "EMPTY_TRANSCRIPT"
