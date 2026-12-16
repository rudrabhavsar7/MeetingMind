from __future__ import annotations

from celery import chain
from celery.canvas import Signature


def build_processing_chain(meeting_id: str, workspace_id: str, object_key: str) -> Signature:
    """Transcribe -> summarize -> embed for one meeting.

    Later steps use immutable signatures (``.si``). A plain ``.s`` would prepend the previous
    task's return value to the next task's arguments, which the summarize/embed tasks do not
    accept. Each step re-reads its inputs from the database instead.
    """
    from app.tasks.embedding import build_embeddings
    from app.tasks.summarization import generate_summary
    from app.tasks.transcription import process_audio

    return chain(
        process_audio.si(meeting_id, workspace_id, object_key),
        generate_summary.si(meeting_id, workspace_id),
        build_embeddings.si(meeting_id, workspace_id),
    )


def build_live_processing_chain(meeting_id: str, workspace_id: str) -> Signature:
    """Assemble stored live-audio parts, then run the normal pipeline on the assembled WAV."""
    import uuid

    from app.services.live_audio import assembled_key
    from app.tasks.embedding import build_embeddings
    from app.tasks.live_audio import finalize_live_audio
    from app.tasks.summarization import generate_summary
    from app.tasks.transcription import process_audio

    object_key = assembled_key(uuid.UUID(workspace_id), uuid.UUID(meeting_id))
    return chain(
        finalize_live_audio.si(meeting_id, workspace_id),
        process_audio.si(meeting_id, workspace_id, object_key),
        generate_summary.si(meeting_id, workspace_id),
        build_embeddings.si(meeting_id, workspace_id),
    )
