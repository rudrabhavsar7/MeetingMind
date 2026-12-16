from __future__ import annotations

import logging
import os
import tempfile

from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="app.tasks.live_audio.finalize_live_audio", max_retries=3)
def finalize_live_audio(self, meeting_id: str, workspace_id: str) -> str:
    """Stitch the stored live-audio parts into one WAV object and return its object key."""
    import asyncio
    import uuid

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
            raise RuntimeError(f"No live audio parts found for meeting {meeting_id}")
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

    try:
        # Not asyncio.run(): it leaves the thread with no event loop, and the next task in this
        # worker process (transcription) calls get_event_loop() and crashes.
        return asyncio.get_event_loop().run_until_complete(_run())
    except Exception as exc:
        raise self.retry(exc=exc, countdown=30) from exc
