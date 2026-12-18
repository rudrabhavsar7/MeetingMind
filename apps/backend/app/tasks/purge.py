"""The retention sweeper, and the second look after a meeting is deleted."""

from __future__ import annotations

import asyncio
import logging
import uuid

from app.core.config import get_settings
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

MAX_RETRIES = 8


@celery_app.task(name="app.tasks.purge.purge_expired")
def purge_expired() -> dict[str, object]:
    """Erase hidden meetings and expired recordings, or only report them unless MEETINGMIND_PURGE_MODE=on."""
    return asyncio.get_event_loop().run_until_complete(_purge_expired())


async def _purge_expired() -> dict[str, object]:
    from app.db.session import AsyncSessionLocal
    from app.models.meeting import Meeting
    from app.services import purge
    from app.services.storage import StorageService

    settings = get_settings()
    enabled = settings.purge_mode == "on" and not settings.sweeper_dry_run
    async with AsyncSessionLocal() as session:
        candidates = await purge.find_deleted_meetings(session) + await purge.find_expired_recordings(session)

    done = 0
    storage = StorageService(settings)
    for candidate in candidates:
        what = "meeting" if candidate.everything else "recording of meeting"
        if not enabled:
            logger.warning("DRY RUN would delete %s %s (%s)", what, candidate.meeting_id, candidate.reason)
            continue
        try:
            async with AsyncSessionLocal() as session:
                meeting = await session.get(Meeting, candidate.meeting_id, with_for_update={"skip_locked": True})
                if meeting is None:
                    continue
                if candidate.everything:
                    await purge.delete_meeting(session, storage, meeting, actor_user_id=None, request_id="sweeper")
                else:
                    await purge.expire_recording(session, storage, meeting)
            logger.info("Deleted %s %s (%s)", what, candidate.meeting_id, candidate.reason)
            done += 1
        except Exception:
            logger.exception("Could not delete %s %s; the next run tries again", what, candidate.meeting_id)
    return {"mode": "on" if enabled else "dry-run", "found": len(candidates), "deleted": done}


@celery_app.task(bind=True, name="app.tasks.purge.purge_leftovers", max_retries=MAX_RETRIES)
def purge_leftovers(self, meeting_id: str, workspace_id: str) -> int:
    """Remove objects a task that was still running wrote after its meeting had been deleted."""

    async def _run() -> int:
        from app.db.session import AsyncSessionLocal
        from app.models.meeting import Meeting
        from app.services.purge import delete_objects_under, meeting_prefix
        from app.services.storage import StorageService

        mid = uuid.UUID(meeting_id)
        async with AsyncSessionLocal() as session:
            if await session.get(Meeting, mid) is not None:
                return 0
        return await delete_objects_under(StorageService(get_settings()), meeting_prefix(uuid.UUID(workspace_id), mid))

    try:
        return asyncio.get_event_loop().run_until_complete(_run())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=min(30 * 2**self.request.retries, 3600)) from exc
