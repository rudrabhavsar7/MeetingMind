"""Erasing meetings and expired recordings: rows, embeddings and stored objects.

A meeting's objects all live under one storage prefix. Storage is emptied first: if that fails nothing
is lost and the request can be repeated, whereas rows deleted first would leave audio nobody can find.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIOutputCitation, AIOutputFeedback, AIProcessingRun, SummaryVersion
from app.models.audit import AuditLog
from app.models.enums import MediaKind, MediaStatus, MeetingStatus
from app.models.meeting import (
    ActionItem,
    Decision,
    MediaObject,
    Meeting,
    MeetingParticipant,
    TranscriptChunk,
    TranscriptSegment,
)
from app.models.workspace import Workspace
from app.services.live_audio import raw_audio_prefixes
from app.services.storage import StorageService


def meeting_prefix(workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    return f"workspaces/{workspace_id}/meetings/{meeting_id}/"


async def delete_objects_under(storage: StorageService, *prefixes: str) -> int:
    keys = [key for prefix in prefixes for key in await storage.list_object_keys(prefix)]
    await storage.delete_objects(keys)
    return len(keys)


async def delete_meeting_rows(session: AsyncSession, meeting_id: uuid.UUID) -> None:
    """Everything the meeting owns, children first: several foreign keys are RESTRICT, so a cascade cannot."""
    await session.execute(update(Meeting).where(Meeting.id == meeting_id).values(current_summary_version_id=None))
    for model in (AIOutputFeedback, AIOutputCitation, ActionItem, Decision, SummaryVersion, AIProcessingRun, TranscriptChunk):
        await session.execute(delete(model).where(model.meeting_id == meeting_id))
    await session.execute(update(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id).values(supersedes_segment_id=None))
    for owned in (TranscriptSegment, MeetingParticipant, MediaObject):
        await session.execute(delete(owned).where(owned.meeting_id == meeting_id))
    await session.execute(delete(Meeting).where(Meeting.id == meeting_id))


def is_too_short(meeting: Meeting, ended_at: datetime, min_seconds: int, now: datetime | None = None) -> bool:
    """Whether a just-stopped capture was too short to hold anything.

    Discarding cannot be undone, so both clocks must agree: the client's (start to stop) and the server's
    (the meeting row's age, with slack for stopping). A skewed or delayed client only keeps the meeting.
    """
    age = ((now or datetime.now(UTC)) - meeting.created_at).total_seconds()
    return min_seconds > 0 and (ended_at - meeting.started_at).total_seconds() < min_seconds and age < min_seconds + 10


async def delete_meeting(
    session: AsyncSession,
    storage: StorageService,
    meeting: Meeting,
    *,
    actor_user_id: uuid.UUID | None,
    request_id: str,
) -> int:
    """Erase one meeting for good and record that it happened (not what was in it). Commits."""
    workspace_id, meeting_id = meeting.workspace_id, meeting.id
    removed = await delete_objects_under(storage, meeting_prefix(workspace_id, meeting_id))
    await delete_meeting_rows(session, meeting_id)
    session.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action="meeting.deleted",
            resource_type="meeting",
            resource_id=meeting_id,
            request_id=request_id,
            audit_metadata={"objects_deleted": removed},
        )
    )
    await session.commit()
    return removed


@dataclass(frozen=True)
class Candidate:
    meeting_id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    reason: str
    everything: bool  # the whole meeting, or only its recording


async def find_deleted_meetings(session: AsyncSession) -> list[Candidate]:
    """Meetings someone deleted back when deleting only hid them."""
    rows = await session.execute(
        select(Meeting.id, Meeting.workspace_id, Meeting.title, Meeting.deleted_at).where(Meeting.deleted_at.is_not(None))
    )
    return [Candidate(i, w, title, f"deleted on {at:%Y-%m-%d}, only hidden", everything=True) for i, w, title, at in rows]


async def find_expired_recordings(session: AsyncSession, now: datetime | None = None) -> list[Candidate]:
    """Kept recordings older than their workspace's retention period. Unfinished meetings are left alone."""
    now = now or datetime.now(UTC)
    recorded = func.coalesce(Meeting.ended_at, Meeting.created_at)
    rows = await session.execute(
        select(Meeting.id, Meeting.workspace_id, Meeting.title, recorded, Workspace.raw_audio_retention_days)
        .join(Workspace, Workspace.id == Meeting.workspace_id)
        .where(
            Meeting.deleted_at.is_(None),
            Meeting.raw_audio_retained.is_(True),
            Meeting.status.in_((MeetingStatus.COMPLETED, MeetingStatus.FAILED)),
            Workspace.raw_audio_retention_days.is_not(None),
        )
    )
    return [
        Candidate(i, w, title, f"recorded {at:%Y-%m-%d}, kept for {days} days", everything=False)
        for i, w, title, at, days in rows
        if at < now - timedelta(days=days)
    ]


async def expire_recording(session: AsyncSession, storage: StorageService, meeting: Meeting) -> int:
    """Delete one meeting's recording; its transcript and notes stay. Commits."""
    removed = await delete_objects_under(storage, *raw_audio_prefixes(meeting.workspace_id, meeting.id))
    meeting.raw_audio_retained = False
    await session.execute(
        update(MediaObject)
        .where(MediaObject.meeting_id == meeting.id, MediaObject.kind.in_((MediaKind.IMPORT, MediaKind.LIVE_AUDIO)))
        .values(status=MediaStatus.DELETED, deleted_at=datetime.now(UTC))
    )
    await session.commit()
    return removed
