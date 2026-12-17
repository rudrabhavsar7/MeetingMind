from __future__ import annotations

import uuid

from app.models.enums import MeetingSourceType
from app.models.meeting import Meeting
from app.services.meeting import MeetingService


async def test_new_meetings_record_their_creator() -> None:
    class Repository:
        async def create_meeting(self, meeting: Meeting) -> Meeting:
            return meeting

    creator = uuid.uuid4()
    meeting = await MeetingService(Repository()).create_meeting(  # type: ignore[arg-type]
        workspace_id=uuid.uuid4(),
        created_by_user_id=creator,
        title="Live",
        source_type=MeetingSourceType.EXTENSION_CAPTURE,
        source_app="google_meet",
    )
    assert meeting.created_by_user_id == creator
