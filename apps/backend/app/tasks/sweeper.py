"""Periodic reconciliation: queue what was never queued, restart what stalled, close dead captures."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.models.enums import MeetingStatus
from app.models.meeting import Meeting
from app.services.processing import awaiting_queue, queue_processing, request_processing
from app.tasks.celery_app import celery_app, visibility_timeout

logger = logging.getLogger(__name__)

PROCESSING = (MeetingStatus.TRANSCRIBING, MeetingStatus.ANALYZING)


@celery_app.task(name="app.tasks.sweeper.sweep_pipeline")
def sweep_pipeline() -> dict[str, int]:
    return asyncio.get_event_loop().run_until_complete(_sweep())


async def _sweep() -> dict[str, int]:
    settings = get_settings()
    now = datetime.now(UTC)
    # Longer than the broker's own redelivery, so that gets the first chance.
    stale_before = now - timedelta(seconds=settings.processing_stale_seconds or visibility_timeout + 600)
    result = {"queued": 0, "restarted": 0, "failed": 0, "closed": 0}

    async def never_queued(meeting: Meeting) -> None:
        # A short grace period leaves the request that is queueing it right now alone.
        requested = meeting.processing_requested_at
        if meeting.status in PROCESSING and awaiting_queue(meeting) and requested and requested < now - timedelta(seconds=60):
            if queue_processing(meeting):
                result["queued"] += 1

    async def stalled(meeting: Meeting) -> None:
        if meeting.status not in PROCESSING or awaiting_queue(meeting) or meeting.updated_at >= stale_before:
            return
        if (meeting.processing_requeues or 0) >= settings.processing_max_requeues:
            meeting.status = MeetingStatus.FAILED
            meeting.last_error_code = "PROCESSING_STALLED"
            meeting.last_error_message = "Processing kept stopping without finishing"
            meeting.processing_requested_at = None
            result["failed"] += 1
            return
        requeues = (meeting.processing_requeues or 0) + 1
        request_processing(meeting, meeting.processing_input_key)
        meeting.processing_requeues = requeues
        if queue_processing(meeting):
            result["restarted"] += 1

    await _each(Meeting.status.in_(PROCESSING) & Meeting.processing_queued_at.is_(None), never_queued)
    await _each(Meeting.status.in_(PROCESSING) & (Meeting.updated_at < stale_before), stalled)
    await _close_dead_captures(now, result)
    if any(result.values()):
        logger.info("Pipeline sweep: %s", result)
    return result


async def _close_dead_captures(now: datetime, result: dict[str, int]) -> None:
    """End recordings that stopped sending audio, processing whatever did arrive."""
    from app.services.live_audio import parts_prefix
    from app.services.storage import StorageService

    settings = get_settings()
    storage = StorageService(settings)

    async def close(meeting: Meeting) -> None:
        if meeting.status != MeetingStatus.RECORDING:
            return
        last_audio = await storage.latest_modified(parts_prefix(meeting.workspace_id, meeting.id))
        if last_audio is not None and last_audio < now - timedelta(seconds=settings.recording_idle_timeout_seconds):
            meeting.ended_at = last_audio
            meeting.status = MeetingStatus.TRANSCRIBING
            request_processing(meeting)
            queue_processing(meeting)
            result["closed"] += 1
        elif last_audio is None and meeting.created_at < now - timedelta(seconds=settings.recording_no_audio_timeout_seconds):
            meeting.ended_at = now
            meeting.status = MeetingStatus.FAILED
            meeting.last_error_code = "NO_AUDIO_CAPTURED"
            meeting.last_error_message = "No audio ever arrived for this recording"
            result["closed"] += 1

    await _each(Meeting.status == MeetingStatus.RECORDING, close)


async def _each(condition: Any, act: Callable[[Meeting], Awaitable[None]]) -> None:
    """Run ``act`` on each matching meeting, one row-locked transaction per meeting."""
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        ids: list[uuid.UUID] = list(await session.scalars(select(Meeting.id).where(condition, Meeting.deleted_at.is_(None))))
    for meeting_id in ids:
        try:
            async with AsyncSessionLocal() as session:
                meeting = await session.get(Meeting, meeting_id, with_for_update={"skip_locked": True})
                if meeting is not None:
                    await act(meeting)  # ``act`` rechecks: the row may have changed since it was listed
                    await session.commit()
        except Exception:
            logger.exception("Could not reconcile meeting %s", meeting_id)
