"""How pipeline tasks retry and fail. What they compute stays in each task."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded

from app.core.config import get_settings
from app.services.storage import ObjectNotFoundError

logger = logging.getLogger(__name__)


class PermanentTaskError(Exception):
    """A failure that running the task again cannot fix."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class PipelineTask(Task):  # type: ignore[misc]
    """Retry transient errors with exponential backoff and jitter; report failure once, when it is final.

    Until then the meeting keeps its "processing" status, so a problem that a retry fixes never
    shows up as a failed meeting.
    """

    abstract = True
    stage = ""
    error_code = ""

    autoretry_for = (Exception,)
    dont_autoretry_for = (PermanentTaskError, ObjectNotFoundError, SoftTimeLimitExceeded)
    max_retries = get_settings().task_max_retries
    retry_backoff = get_settings().task_retry_backoff_seconds
    retry_backoff_max = 600
    retry_jitter = True

    def on_failure(self, exc: Exception, task_id: str, args: Any, kwargs: Any, einfo: Any) -> None:
        meeting_id = str(args[0])
        code = getattr(exc, "code", None) or self.error_code
        try:
            asyncio.get_event_loop().run_until_complete(_record_failure(meeting_id, self.stage, code, str(exc)))
        except Exception:
            logger.exception("Could not record the %s failure for meeting %s", self.stage, meeting_id)


async def _record_failure(meeting_id: str, stage: str, code: str, message: str) -> None:
    from app.db.session import AsyncSessionLocal
    from app.models.enums import MeetingStatus
    from app.models.meeting import Meeting
    from app.tasks.events import emit

    async with AsyncSessionLocal() as session:
        meeting = await session.get(Meeting, uuid.UUID(meeting_id), with_for_update=True)
        # A finished meeting stays finished: a failed regeneration leaves its earlier results in place.
        if meeting is None or meeting.status == MeetingStatus.COMPLETED:
            emit(meeting_id, f"{stage}_failed", code=code)
            return
        meeting.status = MeetingStatus.FAILED
        meeting.last_error_code = code
        meeting.last_error_message = message[:500]
        await session.commit()
    emit(meeting_id, f"{stage}_failed", code=code)
    emit(meeting_id, "meeting_failed", code=code)
