from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.services.pipeline_events import publish_pipeline_event_sync


def emit(meeting_id: str, event_type: str, **fields: Any) -> None:
    """Publish a pipeline progress event for the console (best effort)."""
    publish_pipeline_event_sync(get_settings().redis_url, meeting_id, event_type, **fields)
