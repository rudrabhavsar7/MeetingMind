"""Running a pipeline task again replaces the meeting's rows instead of adding more."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ActionItem, Decision, Meeting, MeetingParticipant, SummaryVersion, TranscriptChunk, TranscriptSegment
from app.models.enums import ActionItemStatus, MeetingStatus, OutputOrigin, SummaryKind
from app.services import transcription
from app.services.ai import MockLLMService
from app.services.storage import StorageService
from app.tasks.embedding import build_embeddings
from app.tasks.summarization import generate_summary
from app.tasks.transcription import process_audio
from tests.database import Database


class FakeSTT:
    async def transcribe_batch(self, meeting_id: uuid.UUID, path: str) -> list[TranscriptSegment]:
        return [
            TranscriptSegment(meeting_id=meeting_id, text=f"line {i}", start_time=i, end_time=i + 1, speaker_label="S", sequence_number=i)
            for i in range(3)
        ]


class FakeDiarization:
    async def diarize_batch(self, meeting_id: uuid.UUID, path: str) -> dict[str, Any]:
        return {"segments": [{"speaker": "SPEAKER_00", "start": 0.0, "end": 3.0}]}


@pytest.fixture(autouse=True)
def providers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stored audio and models that always produce something to store."""

    async def download(self: StorageService, key: str, destination: str) -> None:
        return None

    async def actions(self: MockLLMService, meeting_id: uuid.UUID, text: str) -> list[ActionItem]:
        return [ActionItem(meeting_id=meeting_id, text=t) for t in ("ship it", "tell them")]

    async def decisions(self: MockLLMService, meeting_id: uuid.UUID, text: str) -> list[Decision]:
        return [Decision(meeting_id=meeting_id, title="d", text="use postgres")]

    monkeypatch.setattr(StorageService, "download_to_path", download)
    monkeypatch.setattr(transcription, "build_stt_and_diarization", lambda _settings: (FakeSTT(), FakeDiarization()))
    monkeypatch.setattr(MockLLMService, "extract_action_items", actions)
    monkeypatch.setattr(MockLLMService, "extract_decisions", decisions)


def counts(db: Database, meeting: Meeting) -> dict[str, int]:
    async def _count(session: AsyncSession) -> dict[str, int]:
        models = (TranscriptSegment, MeetingParticipant, SummaryVersion, ActionItem, Decision, TranscriptChunk)
        return {
            m.__name__: await session.scalar(select(func.count()).select_from(m).where(m.meeting_id == meeting.id)) or 0 for m in models
        }

    return db.run(_count)


def status(db: Database, meeting: Meeting) -> MeetingStatus:
    async def _get(session: AsyncSession) -> MeetingStatus:
        found = await session.get(Meeting, meeting.id)
        assert found is not None
        return found.status

    return db.run(_get)


def run(task: Any, meeting: Meeting, *extra: str, task_id: str | None = None) -> Any:
    args = (str(meeting.id), str(meeting.workspace_id), *extra)
    return task.apply(args=args, task_id=task_id, throw=True).get()


def pipeline(meeting: Meeting) -> None:
    run(process_audio, meeting, "imports/clip.wav")
    run(generate_summary, meeting, task_id="first")
    run(build_embeddings, meeting)


def versions(db: Database, meeting: Meeting) -> list[str]:
    async def _get(session: AsyncSession) -> list[str]:
        where = SummaryVersion.meeting_id == meeting.id
        rows = await session.scalars(select(SummaryVersion).where(where).order_by(SummaryVersion.version))
        return [f"{v.version}:{v.kind.value}:{v.status.value}" for v in rows]

    return db.run(_get)


def actions(db: Database, meeting: Meeting) -> tuple[list[str], int]:
    """Shown action items, and how many retired ones are still stored."""

    async def _get(session: AsyncSession) -> tuple[list[str], int]:
        rows = list(await session.scalars(select(ActionItem).where(ActionItem.meeting_id == meeting.id)))
        shown = sorted(f"{i.status.value}:{i.text}" for i in rows if i.deleted_at is None)
        return shown, sum(i.deleted_at is not None for i in rows)

    return db.run(_get)


def test_a_redelivered_task_adds_nothing(db: Database) -> None:
    meeting = db.add_meeting()
    pipeline(meeting)
    first = counts(db, meeting)

    assert run(generate_summary, meeting, task_id="first")["status"] == "skipped"
    run(build_embeddings, meeting)

    assert counts(db, meeting) == first
    assert status(db, meeting) == MeetingStatus.COMPLETED


def test_regenerating_adds_a_current_version_and_keeps_the_earlier_ones(db: Database) -> None:
    meeting = db.add_meeting()
    pipeline(meeting)

    run(generate_summary, meeting, task_id="again")

    assert versions(db, meeting) == ["1:final:superseded", "2:final:current"]
    assert actions(db, meeting) == (["open:ship it", "open:tell them"], 2)

    async def pointer(session: AsyncSession) -> bool:
        found = await session.get(Meeting, meeting.id)
        assert found is not None and found.current_summary_version_id is not None
        version = await session.get(SummaryVersion, found.current_summary_version_id)
        return version is not None and version.version == 2

    assert db.run(pointer)


def test_transcription_redelivered_before_completion_replaces_the_transcript(db: Database) -> None:
    meeting = db.add_meeting()
    run(process_audio, meeting, "imports/clip.wav")
    first = counts(db, meeting)

    run(process_audio, meeting, "imports/clip.wav")

    assert counts(db, meeting) == first


def test_a_transcript_that_output_cites_is_not_replaced(db: Database) -> None:
    meeting = db.add_meeting()
    run(process_audio, meeting, "imports/clip.wav")
    run(generate_summary, meeting)

    assert run(process_audio, meeting, "imports/clip.wav")["status"] == "skipped"


def test_a_completed_meeting_is_not_transcribed_again(db: Database) -> None:
    meeting = db.add_meeting()
    pipeline(meeting)
    first = counts(db, meeting)

    assert run(process_audio, meeting, "imports/clip.wav")["status"] == "skipped"

    assert counts(db, meeting) == first


def test_regenerating_keeps_what_a_user_wrote_or_changed(db: Database) -> None:
    meeting = db.add_meeting()
    pipeline(meeting)

    async def edit(session: AsyncSession) -> None:
        where = ActionItem.meeting_id == meeting.id
        item = (await session.scalars(select(ActionItem).where(where, ActionItem.text == "ship it"))).one()
        time.sleep(0.05)  # a person edits long after the insert
        item.status = ActionItemStatus.COMPLETED
        session.add(ActionItem(workspace_id=meeting.workspace_id, meeting_id=meeting.id, text="mine", origin=OutputOrigin.USER))
        await session.execute(update(SummaryVersion).where(SummaryVersion.meeting_id == meeting.id).values(kind=SummaryKind.USER_EDITED))

    db.run(edit)

    run(generate_summary, meeting, task_id="again")

    assert versions(db, meeting) == ["1:user_edited:superseded", "2:final:current"]
    assert actions(db, meeting)[0] == ["completed:ship it", "open:mine", "open:tell them"]
