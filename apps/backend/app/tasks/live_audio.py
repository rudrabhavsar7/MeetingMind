from __future__ import annotations

import logging
import os
import tempfile
import uuid

from app.tasks.base import PermanentTaskError, PipelineTask
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    base=PipelineTask,
    name="app.tasks.live_audio.finalize_live_audio",
    stage="transcription",
    error_code="TRANSCRIPTION_FAILED",
)
def finalize_live_audio(self, meeting_id: str, workspace_id: str) -> str:
    """Stitch the stored live-audio parts into one WAV object and return its object key."""
    import asyncio

    from app.core.config import get_settings
    from app.services.live_audio import WavAssembler, assembled_key, parts_prefix, start_ms_from_key
    from app.services.storage import StorageService

    settings = get_settings()
    mid = uuid.UUID(meeting_id)
    wid = uuid.UUID(workspace_id)

    async def _run() -> str:
        storage = StorageService(settings)
        keys = await storage.list_object_keys(parts_prefix(wid, mid))
        if not keys:
            # A repeat run after the audio was transcribed and purged has nothing left to do.
            if await _has_transcript(mid):
                return assembled_key(wid, mid)
            raise PermanentTaskError(f"No live audio parts found for meeting {meeting_id}")
        ordered = sorted(keys, key=start_ms_from_key)

        fd, path = tempfile.mkstemp(suffix=".wav", prefix="mm-live-")
        os.close(fd)
        try:
            assembler = WavAssembler(path)
            try:
                for key in ordered:
                    assembler.add(start_ms_from_key(key), await storage.get_object_bytes(key))
            finally:
                assembler.close()
            target = assembled_key(wid, mid)
            await storage.upload_from_path(path, target, "audio/wav")
            logger.info("Assembled %d live audio parts for meeting %s", len(ordered), meeting_id)
            return target
        finally:
            os.unlink(path)

    # Not asyncio.run(): it leaves the thread with no event loop, and the next task in this
    # worker process (transcription) calls get_event_loop() and crashes.
    return asyncio.get_event_loop().run_until_complete(_run())


async def _has_transcript(meeting_id: uuid.UUID) -> bool:
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.meeting import TranscriptSegment

    async with AsyncSessionLocal() as session:
        found = await session.scalar(select(TranscriptSegment.id).where(TranscriptSegment.meeting_id == meeting_id).limit(1))
        return found is not None
