from __future__ import annotations

import logging
import uuid

from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

# 30 s doubling up to an hour: about two hours of storage outage before giving up.
MAX_RETRIES = 8


@celery_app.task(bind=True, name="app.tasks.retention.purge_live_audio", max_retries=MAX_RETRIES)
def purge_live_audio(self, meeting_id: str, workspace_id: str) -> dict[str, object]:
    """Delete a meeting's live audio unless the meeting retains it. Safe to run repeatedly."""
    import asyncio

    from app.core.config import get_settings
    from app.db.session import AsyncSessionLocal
    from app.models.meeting import Meeting
    from app.services.live_audio import live_prefix
    from app.services.storage import StorageService

    mid = uuid.UUID(meeting_id)
    wid = uuid.UUID(workspace_id)

    async def _run() -> dict[str, object]:
        async with AsyncSessionLocal() as session:
            meeting = await session.get(Meeting, mid)
            if not meeting or meeting.workspace_id != wid:
                return {"status": "skipped"}
            if meeting.raw_audio_retained:
                return {"status": "retained"}

        storage = StorageService(get_settings())
        keys = await storage.list_object_keys(live_prefix(wid, mid))
        await storage.delete_objects(keys)
        logger.info("Deleted %d live audio objects for meeting %s", len(keys), meeting_id)
        return {"status": "purged", "deleted": len(keys)}

    try:
        return asyncio.get_event_loop().run_until_complete(_run())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=min(30 * 2**self.request.retries, 3600)) from exc
