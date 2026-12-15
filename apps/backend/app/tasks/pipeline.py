from __future__ import annotations

from celery import chain
from celery.canvas import Signature


def build_processing_chain(meeting_id: str, workspace_id: str, audio_path: str) -> Signature:
    """Transcribe -> summarize -> embed for one meeting.

    Later steps use immutable signatures (``.si``). A plain ``.s`` would prepend the previous
    task's return value to the next task's arguments, which the summarize/embed tasks do not
    accept. Each step re-reads its inputs from the database instead.
    """
    from app.tasks.embedding import build_embeddings
    from app.tasks.summarization import generate_summary
    from app.tasks.transcription import process_audio

    return chain(
        process_audio.si(meeting_id, workspace_id, audio_path),
        generate_summary.si(meeting_id, workspace_id),
        build_embeddings.si(meeting_id, workspace_id),
    )
