"""A task whose worker dies is redelivered, but not forever."""

from __future__ import annotations

from typing import Any

import pytest

from app.models import Meeting
from app.models.enums import MeetingStatus
from app.tasks import base, celery_app
from app.tasks.embedding import build_embeddings
from tests.database import Database


def test_lost_tasks_are_redelivered_after_every_task_could_have_finished() -> None:
    conf = celery_app.conf
    assert conf.task_acks_late and conf.task_reject_on_worker_lost
    assert conf.broker_transport_options["visibility_timeout"] > conf.task_time_limit > conf.task_soft_time_limit


def test_a_task_that_keeps_killing_its_worker_is_given_up(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "_count_delivery", lambda _attempt: 4)
    meeting = db.add_meeting(status=MeetingStatus.ANALYZING)

    build_embeddings.apply(args=(str(meeting.id), str(meeting.workspace_id)))

    async def _get(session: Any) -> Meeting:
        return await session.get(Meeting, meeting.id)

    found = db.run(_get)
    assert found.status == MeetingStatus.FAILED
    assert "worker was lost" in (found.last_error_message or "")
