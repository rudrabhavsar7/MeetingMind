"""A request to process a meeting survives a broker outage, and abandoned work is picked up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update

from app.core.config import get_settings
from app.models import Meeting, SummaryVersion
from app.models.enums import MeetingStatus, SummaryKind, SummaryStatus
from app.services.processing import request_processing
from app.services.storage import StorageService
from app.tasks import pipeline
from app.tasks.sweeper import sweep_pipeline
from tests.database import Database

LONG_AGO = datetime.now(UTC) - timedelta(days=1)


class Broker:
    def __init__(self) -> None:
        self.up = True
        self.queued: list[str] = []

    def chain(self, meeting_id: str, *_: str) -> Any:
        def apply_async() -> Any:
            if not self.up:
                raise ConnectionError("broker is down")
            self.queued.append(meeting_id)
            return SimpleNamespace(id="task-1")

        return SimpleNamespace(apply_async=apply_async)


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch) -> Broker:
    fake = Broker()
    monkeypatch.setattr(pipeline, "build_live_processing_chain", fake.chain)
    monkeypatch.setattr(pipeline, "build_processing_chain", fake.chain)
    return fake


@pytest.fixture
def audio(monkeypatch: pytest.MonkeyPatch) -> dict[str, datetime]:
    """When each meeting last stored audio, by meeting id."""
    newest: dict[str, datetime] = {}

    async def latest(self: StorageService, prefix: str) -> datetime | None:
        return next((at for key, at in newest.items() if key in prefix), None)

    monkeypatch.setattr(StorageService, "latest_modified", latest)
    return newest


def read(db: Database, meeting: Meeting) -> Meeting:
    async def _get(session: Any) -> Meeting:
        return await session.get(Meeting, meeting.id)

    return db.run(_get)


def set_fields(db: Database, meeting: Meeting, **values: Any) -> None:
    async def _set(session: Any) -> None:
        await session.execute(update(Meeting).where(Meeting.id == meeting.id).values(**values))

    db.run(_set)


def test_a_request_that_could_not_be_queued_is_queued_once_the_broker_is_back(
    db: Database, broker: Broker, audio: dict[str, datetime]
) -> None:
    meeting = db.add_meeting()
    set_fields(db, meeting, processing_requested_at=LONG_AGO)

    broker.up = False
    assert sweep_pipeline()["queued"] == 0
    broker.up = True
    assert sweep_pipeline()["queued"] == 1
    assert sweep_pipeline()["queued"] == 0

    assert broker.queued == [str(meeting.id)]
    assert read(db, meeting).processing_queued_at is not None


def test_stalled_processing_is_restarted_a_limited_number_of_times(db: Database, broker: Broker, audio: dict[str, datetime]) -> None:
    meeting = db.add_meeting(status=MeetingStatus.ANALYZING)
    for expected in (1, 2, 3):
        set_fields(db, meeting, updated_at=LONG_AGO)
        assert sweep_pipeline()["restarted"] == 1
        assert read(db, meeting).processing_requeues == expected

    set_fields(db, meeting, updated_at=LONG_AGO)
    assert sweep_pipeline()["failed"] == 1
    assert read(db, meeting).last_error_code == "PROCESSING_STALLED"
    assert len(broker.queued) == 3


def test_an_idle_recording_is_ended_and_processed(db: Database, broker: Broker, audio: dict[str, datetime]) -> None:
    idle = db.add_meeting(status=MeetingStatus.RECORDING, created_at=LONG_AGO - timedelta(minutes=10))
    live = db.add_meeting(status=MeetingStatus.RECORDING)
    silent = db.add_meeting(status=MeetingStatus.RECORDING, created_at=LONG_AGO)
    audio[str(idle.id)] = LONG_AGO
    audio[str(live.id)] = datetime.now(UTC)

    assert sweep_pipeline()["closed"] == 2

    assert read(db, idle).status == MeetingStatus.TRANSCRIBING
    assert read(db, idle).ended_at == LONG_AGO
    assert read(db, live).status == MeetingStatus.RECORDING
    assert read(db, silent).last_error_code == "NO_AUDIO_CAPTURED"
    assert broker.queued == [str(idle.id)]


def test_requesting_processing_resets_the_queue_stamp() -> None:
    meeting = Meeting(processing_queued_at=LONG_AGO, processing_requeues=2)
    request_processing(meeting, "imports/a.wav")
    assert meeting.processing_queued_at is None and meeting.processing_requeues == 0


def test_the_idle_cutoff_is_configurable(db: Database, broker: Broker, audio: dict[str, datetime], monkeypatch: pytest.MonkeyPatch) -> None:
    meeting = db.add_meeting(status=MeetingStatus.RECORDING)
    audio[str(meeting.id)] = datetime.now(UTC) - timedelta(minutes=10)

    assert sweep_pipeline()["closed"] == 0

    monkeypatch.setattr(get_settings(), "live_idle_timeout_minutes", 5)
    assert sweep_pipeline()["closed"] == 1


def test_a_dry_run_reports_without_changing_anything(
    db: Database, broker: Broker, audio: dict[str, datetime], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(get_settings(), "sweeper_dry_run", True)
    unqueued = db.add_meeting()
    set_fields(db, unqueued, processing_requested_at=LONG_AGO)
    stalled = db.add_meeting(status=MeetingStatus.ANALYZING)
    set_fields(db, stalled, updated_at=LONG_AGO)
    idle = db.add_meeting(status=MeetingStatus.RECORDING)
    audio[str(idle.id)] = LONG_AGO
    silent = db.add_meeting(status=MeetingStatus.RECORDING, created_at=LONG_AGO)
    before = {m.id: (read(db, m).status, read(db, m).updated_at) for m in (unqueued, stalled, idle, silent)}

    assert sweep_pipeline() == {"queued": 1, "restarted": 1, "failed": 0, "closed": 2}

    assert broker.queued == []
    assert {m.id: (read(db, m).status, read(db, m).updated_at) for m in (unqueued, stalled, idle, silent)} == before
    for meeting in (unqueued, stalled, idle, silent):
        assert str(meeting.id) in caplog.text
    assert "would delete its raw audio" in caplog.text


def test_a_stalled_meeting_with_a_summary_is_only_indexed_again(
    db: Database, broker: Broker, audio: dict[str, datetime], monkeypatch: pytest.MonkeyPatch
) -> None:
    indexed: list[str] = []
    monkeypatch.setattr(
        "app.tasks.embedding.build_embeddings.si",
        lambda meeting_id, _w: SimpleNamespace(apply_async=lambda: indexed.append(meeting_id) or SimpleNamespace(id="t")),
    )
    meeting = db.add_meeting(status=MeetingStatus.ANALYZING)

    async def add_summary(session: Any) -> None:
        session.add(
            SummaryVersion(
                workspace_id=meeting.workspace_id,
                meeting_id=meeting.id,
                version=1,
                kind=SummaryKind.FINAL,
                executive_summary="s",
                status=SummaryStatus.CURRENT,
            )
        )

    db.run(add_summary)
    set_fields(db, meeting, updated_at=LONG_AGO)

    sweep_pipeline()

    assert indexed == [str(meeting.id)] and broker.queued == []
