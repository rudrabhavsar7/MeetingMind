"""List what the retention sweeper would delete, without deleting anything: ``python -m app.cli.purge_report``."""

from __future__ import annotations

import asyncio

from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import AsyncSessionLocal
from app.models.meeting import ActionItem, Decision, TranscriptChunk, TranscriptSegment
from app.services import purge
from app.services.live_audio import raw_audio_prefixes
from app.services.storage import StorageService


async def report() -> None:
    storage = StorageService(get_settings())
    async with AsyncSessionLocal() as session:
        deleted = await purge.find_deleted_meetings(session)
        expired = await purge.find_expired_recordings(session)
        total = 0
        for candidate in deleted + expired:
            if candidate.everything:
                prefixes: tuple[str, ...] = (purge.meeting_prefix(candidate.workspace_id, candidate.meeting_id),)
            else:
                prefixes = raw_audio_prefixes(candidate.workspace_id, candidate.meeting_id)
            objects = sum([len(await storage.list_object_keys(prefix)) for prefix in prefixes])
            total += objects
            rows = ""
            if candidate.everything:
                counts = []
                for model, name in (
                    (TranscriptSegment, "segments"),
                    (TranscriptChunk, "embedded chunks"),
                    (ActionItem, "action items"),
                    (Decision, "decisions"),
                ):
                    found = await session.scalar(select(func.count()).select_from(model).where(model.meeting_id == candidate.meeting_id))
                    counts.append(f"{found} {name}")
                rows = f", {', '.join(counts)}"
            what = "MEETING  " if candidate.everything else "RECORDING"
            print(f"{what} {candidate.meeting_id} {candidate.title!r}: {candidate.reason}; {objects} stored objects{rows}")
    print(f"Would delete {len(deleted)} meetings and {len(expired)} recordings ({total} stored objects). Nothing was changed.")


if __name__ == "__main__":
    asyncio.run(report())
