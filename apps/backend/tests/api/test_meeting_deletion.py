"""Deleting a meeting erases it, and the sweeper enforces retention only when told to."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import create_access_token
from app.main import create_app
from app.models import (
    ActionItem,
    AIOutputCitation,
    AIProcessingRun,
    AuditLog,
    Decision,
    MediaObject,
    Meeting,
    SummaryVersion,
    TranscriptChunk,
    TranscriptSegment,
    Workspace,
    WorkspaceMembership,
)
from app.models.enums import (
    AIProcessingMode,
    AIProcessingStage,
    MediaKind,
    MediaStatus,
    MeetingStatus,
    SummaryKind,
    SummaryStatus,
    WorkspaceRole,
)
from app.services.storage import StorageError, StorageService
from app.tasks.purge import purge_expired, purge_leftovers
from app.tasks.sweeper import sweep_pipeline
from tests.database import Database

OWNED = (TranscriptSegment, TranscriptChunk, SummaryVersion, ActionItem, Decision, AIOutputCitation, AIProcessingRun, MediaObject)


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Object keys in a fake bucket."""
    keys: set[str] = set()

    async def listing(self: StorageService, prefix: str) -> list[str]:
        return sorted(key for key in keys if key.startswith(prefix))

    async def remove(self: StorageService, doomed: list[str]) -> None:
        keys.difference_update(doomed)

    monkeypatch.setattr(StorageService, "list_object_keys", listing)
    monkeypatch.setattr(StorageService, "delete_objects", remove)
    monkeypatch.setattr(purge_leftovers, "apply_async", lambda *_, **__: None)
    return keys


@pytest.fixture
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def full_meeting(db: Database, stored: set[str], **fields: Any) -> Meeting:
    """A processed meeting with one of everything it can own, and stored audio."""
    meeting = db.add_meeting(**({"status": MeetingStatus.COMPLETED, "raw_audio_retained": True} | fields))

    async def _fill(session: Any) -> None:
        ids = {"workspace_id": meeting.workspace_id, "meeting_id": meeting.id}
        segment = TranscriptSegment(**ids, speaker_label="S", start_time=0, end_time=1, sequence_number=0, text="secret words")
        session.add(segment)
        await session.flush()
        run = AIProcessingRun(
            **ids,
            stage=AIProcessingStage.SUMMARY,
            mode=AIProcessingMode.FINAL,
            provider="p",
            model="m",
            prompt_version="1",
            input_first_segment_id=segment.id,
            input_last_segment_id=segment.id,
            input_hash="h",
            started_at=datetime.now(UTC),
        )
        session.add(run)
        await session.flush()
        summary = SummaryVersion(
            **ids, ai_processing_run_id=run.id, version=1, kind=SummaryKind.FINAL, executive_summary="s", status=SummaryStatus.CURRENT
        )
        action = ActionItem(**ids, ai_processing_run_id=run.id, text="do it")
        session.add_all([summary, action, Decision(**ids, title="d", text="decided")])
        await session.flush()
        (await session.get(Meeting, meeting.id)).current_summary_version_id = summary.id
        session.add_all(
            [
                TranscriptChunk(
                    **ids,
                    first_segment_id=segment.id,
                    last_segment_id=segment.id,
                    text="secret words",
                    start_time=0,
                    end_time=1,
                    content_hash="h",
                    chunker_version="1",
                    embedding_model="m",
                    embedding=[0.1] * 768,
                ),
                AIOutputCitation(**ids, transcript_segment_id=segment.id, action_item_id=action.id, start_time=0, end_time=1),
                MediaObject(
                    **ids, kind=MediaKind.LIVE_AUDIO, object_key="k", content_type="audio/wav", size_bytes=1, status=MediaStatus.READY
                ),
            ]
        )

    db.run(_fill)
    stored.add(f"workspaces/{meeting.workspace_id}/meetings/{meeting.id}/live/audio.wav")
    return meeting


def rows(db: Database, meeting: Meeting) -> int:
    async def _count(session: Any) -> int:
        total = 0
        for model in OWNED:
            total += await session.scalar(select(func.count()).select_from(model).where(model.meeting_id == meeting.id))
        return total + await session.scalar(select(func.count()).select_from(Meeting).where(Meeting.id == meeting.id))

    return db.run(_count)


def admin(db: Database, meeting: Meeting) -> dict[str, str]:
    async def _add(session: Any) -> None:
        session.add(WorkspaceMembership(user_id=meeting.created_by_user_id, workspace_id=meeting.workspace_id, role=WorkspaceRole.OWNER))

    db.run(_add)
    settings = get_settings()
    token = create_access_token(
        subject=meeting.created_by_user_id,
        secret=settings.jwt_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
        expires_delta=timedelta(minutes=5),
    )
    return {"Authorization": f"Bearer {token}"}


def url(meeting: Meeting) -> str:
    return f"/api/v1/workspaces/{meeting.workspace_id}/meetings/{meeting.id}"


def test_deleting_a_meeting_removes_its_rows_embeddings_and_audio(db: Database, client: TestClient, stored: set[str]) -> None:
    meeting, other = full_meeting(db, stored), full_meeting(db, stored)
    assert rows(db, meeting) == len(OWNED) + 1

    assert client.delete(url(meeting), headers=admin(db, meeting)).status_code == 204

    assert rows(db, meeting) == 0
    assert rows(db, other) == len(OWNED) + 1
    assert stored == {f"workspaces/{other.workspace_id}/meetings/{other.id}/live/audio.wav"}

    async def _audit(session: Any) -> AuditLog:
        return await session.scalar(select(AuditLog).where(AuditLog.resource_id == meeting.id))

    entry = db.run(_audit)
    assert (entry.action, entry.actor_user_id) == ("meeting.deleted", meeting.created_by_user_id)


def test_nothing_is_deleted_when_storage_is_down(
    db: Database, client: TestClient, stored: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    meeting = full_meeting(db, stored)

    async def down(self: StorageService, prefix: str) -> list[str]:
        raise StorageError("down")

    monkeypatch.setattr(StorageService, "list_object_keys", down)

    assert client.delete(url(meeting), headers=admin(db, meeting)).status_code == 503
    assert rows(db, meeting) == len(OWNED) + 1


def test_a_meeting_still_recording_is_not_deleted(db: Database, client: TestClient, stored: set[str]) -> None:
    meeting = full_meeting(db, stored, status=MeetingStatus.RECORDING)

    assert client.delete(url(meeting), headers=admin(db, meeting)).status_code == 409
    assert rows(db, meeting) == len(OWNED) + 1


def aged(db: Database, stored: set[str], days_old: int, retention: int | None, **fields: Any) -> Meeting:
    meeting = full_meeting(db, stored, ended_at=datetime.now(UTC) - timedelta(days=days_old), **fields)

    async def _set(session: Any) -> None:
        (await session.get(Workspace, meeting.workspace_id)).raw_audio_retention_days = retention

    db.run(_set)
    return meeting


def test_the_sweeper_changes_nothing_in_dry_run(db: Database, stored: set[str], caplog: pytest.LogCaptureFixture) -> None:
    old = aged(db, stored, days_old=40, retention=30)
    hidden = full_meeting(db, stored, deleted_at=datetime.now(UTC))

    result = purge_expired()

    assert result == {"mode": "dry-run", "found": 2, "deleted": 0}
    assert len(stored) == 2 and rows(db, old) == rows(db, hidden) == len(OWNED) + 1
    assert f"DRY RUN would delete recording of meeting {old.id}" in caplog.text
    assert f"DRY RUN would delete meeting {hidden.id}" in caplog.text


def test_the_sweeper_enforces_retention_when_on(db: Database, stored: set[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "purge_mode", "on")
    old = aged(db, stored, days_old=40, retention=30)
    recent = aged(db, stored, days_old=10, retention=30)
    unlimited = aged(db, stored, days_old=400, retention=None)
    unfinished = aged(db, stored, days_old=40, retention=30, status=MeetingStatus.TRANSCRIBING)
    hidden = full_meeting(db, stored, deleted_at=datetime.now(UTC))

    assert purge_expired() == {"mode": "on", "found": 2, "deleted": 2}

    assert rows(db, hidden) == 0
    assert rows(db, old) == len(OWNED) + 1  # the transcript and notes stay
    assert {key.split("/")[3] for key in stored} == {str(recent.id), str(unlimited.id), str(unfinished.id)}
    assert purge_expired()["found"] == 0


def test_the_second_check_removes_only_objects_of_meetings_that_are_gone(db: Database, stored: set[str]) -> None:
    meeting = full_meeting(db, stored)
    gone = uuid.uuid4()
    stored.add(f"workspaces/{meeting.workspace_id}/meetings/{gone}/live/audio.wav")

    assert purge_leftovers(str(meeting.id), str(meeting.workspace_id)) == 0
    assert purge_leftovers(str(gone), str(meeting.workspace_id)) == 1
    assert len(stored) == 1


# A capture stopped within a few seconds is discarded, not turned into a failed meeting.


def capture(db: Database, stored: set[str], seconds: float, age: float | None = None) -> Meeting:
    """A recording that started ``seconds`` before now and whose row is ``age`` seconds old."""
    now = datetime.now(UTC)
    meeting = db.add_meeting(
        status=MeetingStatus.RECORDING,
        started_at=now - timedelta(seconds=seconds),
        created_at=now - timedelta(seconds=seconds if age is None else age),
    )
    stored.add(f"workspaces/{meeting.workspace_id}/meetings/{meeting.id}/live/parts/000000000000.pcm")
    return meeting


def exists(db: Database, meeting: Meeting) -> bool:
    async def _get(session: Any) -> Meeting | None:
        return await session.get(Meeting, meeting.id)

    return db.run(_get) is not None


def stop(client: TestClient, db: Database, meeting: Meeting) -> Any:
    body = {"ended_at": datetime.now(UTC).isoformat(), "reason": "user_stopped"}
    return client.post(f"{url(meeting)}/end", headers=admin(db, meeting), json=body)


def test_stopping_after_a_moment_discards_the_capture(
    db: Database,
    client: TestClient,
    stored: set[str],
) -> None:
    meeting = capture(db, stored, seconds=0.4)

    response = stop(client, db, meeting)

    assert (response.status_code, response.json()["data"]["status"]) == (200, "discarded")
    assert not exists(db, meeting)
    assert stored == set()


def test_a_real_capture_is_processed(
    db: Database,
    client: TestClient,
    stored: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.v1.meetings.queue_processing", lambda _: "task")
    meeting = capture(db, stored, seconds=40)

    assert stop(client, db, meeting).json()["data"]["status"] == "transcribing"
    assert exists(db, meeting) and len(stored) == 1


def test_a_client_with_a_wrong_clock_cannot_get_a_long_recording_discarded(
    db: Database,
    client: TestClient,
    stored: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.v1.meetings.queue_processing", lambda _: "task")
    meeting = capture(db, stored, seconds=1, age=600)  # claims one second; the server saw ten minutes

    assert stop(client, db, meeting).json()["data"]["status"] == "transcribing"
    assert exists(db, meeting)


def test_the_sweeper_discards_an_abandoned_capture_of_a_few_seconds(
    db: Database,
    stored: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meeting = capture(db, stored, seconds=3600)

    async def latest(self: StorageService, prefix: str) -> datetime:
        return meeting.created_at + timedelta(seconds=2)

    monkeypatch.setattr(StorageService, "latest_modified", latest)

    assert sweep_pipeline()["closed"] == 1
    assert not exists(db, meeting) and stored == set()
