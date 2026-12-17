"""How pipeline tasks retry and fail. What they compute stays in each task."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, cast

import redis
from celery import Task
from celery.exceptions import SoftTimeLimitExceeded

from app.core.config import get_settings
from app.services.providers import ProviderRejected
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
    dont_autoretry_for = (PermanentTaskError, ProviderRejected, ObjectNotFoundError, SoftTimeLimitExceeded)
    max_retries = get_settings().task_max_retries
    retry_backoff = get_settings().task_retry_backoff_seconds
    retry_backoff_max = 600
    retry_jitter = True

    def retry(self, *args: Any, **kwargs: Any) -> Any:
        # A rate-limited provider says when to come back; do not come back sooner.
        retry_after = getattr(kwargs.get("exc"), "retry_after", None)
        if retry_after:
            kwargs["countdown"] = max(kwargs.get("countdown") or 0, retry_after)
        return super().retry(*args, **kwargs)

    def before_start(self, task_id: str, args: Any, kwargs: Any) -> None:
        deliveries = _count_delivery(f"{task_id}:{self.request.retries}")
        if deliveries > get_settings().task_max_deliveries:
            raise PermanentTaskError(f"Gave up after the worker was lost {deliveries - 1} times running this task")

    def on_failure(self, exc: Exception, task_id: str, args: Any, kwargs: Any, einfo: Any) -> None:
        meeting_id = str(args[0])
        code = getattr(exc, "code", None) or self.error_code
        try:
            asyncio.get_event_loop().run_until_complete(_record_failure(meeting_id, self.stage, code, str(exc)))
        except Exception:
            logger.exception("Could not record the %s failure for meeting %s", self.stage, meeting_id)


def _count_delivery(attempt: str) -> int:
    """How often this attempt has been started. Best effort: without Redis there is no count."""
    try:
        client = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            key = f"mm:deliveries:{attempt}"
            count = cast(int, client.incr(key))
            client.expire(key, 86_400)
            return count
        finally:
            client.close()
    except Exception:
        logger.warning("Could not count the delivery of task %s", attempt, exc_info=True)
        return 1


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
        meeting.processing_requested_at = None
        meeting.last_error_code = code
        meeting.last_error_message = message[:500]
        await session.commit()
    emit(meeting_id, f"{stage}_failed", code=code)
    emit(meeting_id, "meeting_failed", code=code)
