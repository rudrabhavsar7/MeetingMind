from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.services.pipeline_events import publish_pipeline_event_sync


def emit(meeting_id: str, event_type: str, **fields: Any) -> None:
    """Publish a pipeline progress event for the console (best effort)."""
    publish_pipeline_event_sync(get_settings().redis_url, meeting_id, event_type, **fields)


def emit_failure(task: Any, meeting_id: str, stage: str, code: str) -> None:
    """Tell clients a stage failed — but only once retries are exhausted, so a transient error
    that a retry fixes never shows up as a failed meeting."""
    if task.request.retries >= task.max_retries:
        emit(meeting_id, f"{stage}_failed", code=code)
        emit(meeting_id, "meeting_failed", code=code)
