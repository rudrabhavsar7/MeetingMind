"""The processing outbox: save "this meeting needs processing", then queue it.

The request is committed to Postgres with the status change, so a Redis outage cannot lose it:
whatever is not queued is picked up by ``app.tasks.sweeper``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from app.models.meeting import Meeting

logger = logging.getLogger(__name__)


def request_processing(meeting: Meeting, input_key: str | None = None) -> None:
    """Mark the meeting as needing the pipeline. Commit before calling ``queue_processing``.

    ``input_key`` is the uploaded recording; without it the live-audio parts are assembled.
    """
    meeting.processing_requested_at = datetime.now(UTC)
    meeting.processing_queued_at = None
    meeting.processing_input_key = input_key
    meeting.processing_requeues = 0


def awaiting_queue(meeting: Meeting) -> bool:
    return meeting.processing_requested_at is not None and meeting.processing_queued_at is None


def queue_processing(meeting: Meeting, only_embeddings: bool = False) -> str | None:
    """Queue the pipeline and stamp the meeting. Returns None if the broker cannot be reached.

    ``only_embeddings`` is for a meeting that already has its summary and just needs indexing.
    """
    from app.tasks.embedding import build_embeddings
    from app.tasks.pipeline import build_live_processing_chain, build_processing_chain

    meeting_id, workspace_id = str(meeting.id), str(meeting.workspace_id)
    try:
        if only_embeddings:
            chain = build_embeddings.si(meeting_id, workspace_id)
        elif meeting.processing_input_key:
            chain = build_processing_chain(meeting_id, workspace_id, meeting.processing_input_key)
        else:
            chain = build_live_processing_chain(meeting_id, workspace_id)
        task_id = str(chain.apply_async().id)
    except Exception:
        logger.exception("Could not queue processing for meeting %s; the sweeper will retry", meeting_id)
        return None
    meeting.processing_queued_at = datetime.now(UTC)
    return task_id
