from __future__ import annotations

import logging
import uuid

from app.tasks.base import PermanentTaskError, PipelineTask
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _schedule_purge(meeting_id: str, workspace_id: str) -> None:
    """Queue deletion of the raw audio. A broker error must not fail a finished transcription."""
    from app.tasks.retention import purge_live_audio

    try:
        purge_live_audio.delay(meeting_id, workspace_id)
    except Exception:
        logger.exception("Could not queue the audio purge for meeting %s; its audio is still stored", meeting_id)


@celery_app.task(
    bind=True,
    base=PipelineTask,
    name="app.tasks.transcription.process_audio",
    stage="transcription",
    error_code="TRANSCRIPTION_FAILED",
)
def process_audio(self, meeting_id: str, workspace_id: str, object_key: str) -> dict[str, object]:
    import asyncio
    import os
    import tempfile
    from datetime import UTC, datetime

    from sqlalchemy import delete, select

    from app.core.config import get_settings
    from app.db.session import AsyncSessionLocal
    from app.models.ai import SummaryVersion
    from app.models.enums import MeetingStatus
    from app.models.meeting import Meeting, MeetingParticipant, TranscriptChunk, TranscriptSegment
    from app.models.workspace import Workspace
    from app.services.glossary import glossary_prompt
    from app.services.live_audio import raw_audio_prefixes
    from app.services.storage import StorageService
    from app.services.transcription import build_stt_and_diarization
    from app.tasks.events import emit

    settings = get_settings()
    mid = uuid.UUID(meeting_id)
    wid = uuid.UUID(workspace_id)
    is_raw_audio = object_key.startswith(raw_audio_prefixes(wid, mid))

    async def _run():
        async with AsyncSessionLocal() as session:
            meeting = await session.get(Meeting, mid)
            if not meeting:
                logger.error("Meeting %s not found", meeting_id)
                return {"status": "error", "detail": "meeting_not_found"}

            # A redelivery after success must not fail the meeting because its audio was purged.
            if (
                is_raw_audio
                and not meeting.raw_audio_retained
                and meeting.status in (MeetingStatus.ANALYZING, MeetingStatus.COMPLETED)
                and not await StorageService(settings).object_exists(object_key)
            ):
                return {"status": "skipped", "detail": "already_transcribed"}

            # A finished meeting keeps its transcript: replacing it would also drop its search chunks.
            if meeting.status == MeetingStatus.COMPLETED:
                return {"status": "skipped", "detail": "already_completed"}
            # Existing output cites these segments: replacing them would delete its citations.
            if await session.scalar(select(SummaryVersion.id).where(SummaryVersion.meeting_id == mid).limit(1)):
                return {"status": "skipped", "detail": "already_summarized"}

            meeting.status = MeetingStatus.TRANSCRIBING
            await session.commit()
            emit(meeting_id, "transcription_started")

            stt, diar = build_stt_and_diarization(settings)
            workspace = await session.get(Workspace, wid)
            stt.prompt = glossary_prompt(getattr(workspace, "settings", None))

            # The audio lives in object storage; the API and worker do not share a filesystem.
            fd, file_path = tempfile.mkstemp(prefix="mm-audio-", suffix=os.path.splitext(object_key)[1] or ".wav")
            os.close(fd)
            try:
                await StorageService(settings).download_to_path(object_key, file_path)
                try:
                    segments = await stt.transcribe_batch(mid, file_path)
                except ValueError as exc:
                    if type(exc).__name__ != "InvalidDataError":  # PyAV: not decodable audio
                        raise
                    raise PermanentTaskError("The audio could not be decoded") from exc
                diarization = await diar.diarize_batch(mid, file_path)

                speaker_map: dict[str, str] = {}
                diar_segments = diarization.get("segments", [])
                for seg in diar_segments:
                    speaker_map[seg["speaker"]] = f"Speaker {seg['speaker'][-1:]}" if seg["speaker"] else "Unknown"

                # Replace whatever an earlier run stored, in the same transaction as the new rows. The row
                # lock makes a concurrent duplicate wait instead of adding a second copy.
                await session.refresh(meeting, with_for_update=True)
                await session.execute(delete(TranscriptChunk).where(TranscriptChunk.meeting_id == mid))
                await session.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == mid))
                await session.execute(
                    delete(MeetingParticipant).where(
                        MeetingParticipant.meeting_id == mid, MeetingParticipant.source_participant_id.is_(None)
                    )
                )

                for idx, seg in enumerate(segments):
                    matched_speaker = "SPEAKER_00"
                    for ds in diar_segments:
                        if ds["start"] <= seg.start_time <= ds["end"] or ds["start"] <= seg.end_time <= ds["end"]:
                            matched_speaker = ds["speaker"]
                            break
                    seg.speaker_label = matched_speaker
                    seg.sequence_number = idx
                    seg.workspace_id = wid
                    session.add(seg)

                participants: dict[str, MeetingParticipant] = {}
                for ds in diar_segments:
                    spk = ds["speaker"]
                    if spk not in participants:
                        p = MeetingParticipant(
                            workspace_id=wid,
                            meeting_id=mid,
                            display_name=speaker_map.get(spk, spk),
                            first_seen_at=datetime.fromtimestamp(ds["start"], tz=UTC),
                            last_seen_at=datetime.fromtimestamp(ds["end"], tz=UTC),
                        )
                        session.add(p)
                        participants[spk] = p

                meeting.status = MeetingStatus.ANALYZING
                meeting.duration_seconds = int((meeting.ended_at - meeting.started_at).total_seconds()) if meeting.ended_at else None
                await session.commit()
                emit(meeting_id, "transcription_completed", segments=len(segments))
                if is_raw_audio and not meeting.raw_audio_retained:
                    _schedule_purge(meeting_id, workspace_id)

                return {
                    "status": "completed",
                    "meeting_id": meeting_id,
                    "segments_created": len(segments),
                    "speakers_found": len(participants),
                }
            finally:
                if os.path.exists(file_path):
                    os.unlink(file_path)

    return asyncio.get_event_loop().run_until_complete(_run())
