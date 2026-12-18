from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.demo_limit import demo_meeting_limit
from app.api.dependencies import require_admin, require_member, require_workspace_member
from app.api.extension_auth import require_contributor_or_extension
from app.api.v1.meeting_actions import router as meeting_actions_router
from app.api.v1.transcript import router as transcript_router
from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.models.enums import MediaKind, MeetingSourceApp, MeetingSourceType, MeetingStatus
from app.models.meeting import ActionItem, Decision, MediaObject, TranscriptSegment
from app.models.workspace import WorkspaceMembership
from app.schemas.meeting import (
    EndMeetingEnvelope,
    EndMeetingRequest,
    EndMeetingResponse,
    ImportCompleteEnvelope,
    ImportCompleteRequest,
    ImportCompleteResponse,
    LiveMeetingCreate,
    LiveMeetingEnvelope,
    LiveMeetingResponse,
    MeetingDetailEnvelope,
    MeetingDetailResponse,
    MeetingListEnvelope,
    MeetingListItem,
    MeetingListMeta,
    MeetingResponse,
    PresignedUrlEnvelope,
    PresignedUrlRequest,
    PresignedUrlResponse,
    StreamTokenRefreshEnvelope,
    StreamTokenRefreshRequest,
    StreamTokenRefreshResponse,
)
from app.services import purge
from app.services.live_audio import FrameError, LiveAudioWriter, assembled_key, import_prefix, parse_frame
from app.services.meeting import MeetingService, SqlAlchemyMeetingRepository
from app.services.processing import awaiting_queue, queue_processing, request_processing
from app.services.storage import StorageError, StorageService
from app.services.stream_tokens import StreamTokenService, get_stream_token_service
from app.tasks.purge import purge_leftovers

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(meeting_actions_router)
router.include_router(transcript_router)


async def get_meeting_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MeetingService:
    return MeetingService(SqlAlchemyMeetingRepository(session))


async def get_storage_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> StorageService:
    return StorageService(settings)


@router.get("", response_model=MeetingListEnvelope, summary="List meetings in a workspace")
async def list_meetings(
    workspace_id: uuid.UUID,
    membership: Annotated[WorkspaceMembership, Depends(require_workspace_member)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    limit: int = 50,
) -> MeetingListEnvelope:
    meetings, next_cursor = await meeting_service.list_meetings(workspace_id, limit=limit)
    items = []
    for m in meetings:
        participant_count = await meeting_service.get_participant_count(m.id)
        summary_preview = await meeting_service.get_summary_preview(m.id)
        items.append(
            MeetingListItem(
                id=m.id,
                workspace_id=m.workspace_id,
                title=m.title,
                status=m.status.value,
                source_type=m.source_type.value,
                source_app=m.source_app,
                started_at=m.started_at,
                ended_at=m.ended_at,
                duration_seconds=m.duration_seconds,
                participant_count=participant_count,
                summary_preview=summary_preview,
            )
        )
    return MeetingListEnvelope(
        data=items,
        meta=MeetingListMeta(next_cursor=next_cursor, has_more=next_cursor is not None, limit=limit),
    )


@router.get("/{meeting_id}", response_model=MeetingDetailEnvelope, summary="Get meeting detail")
async def get_meeting_detail(
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    membership: Annotated[WorkspaceMembership, Depends(require_workspace_member)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
) -> MeetingDetailEnvelope:
    meeting = await meeting_service.get_meeting_detail(meeting_id, workspace_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    participant_count = await meeting_service.get_participant_count(meeting.id)
    return MeetingDetailEnvelope(
        data=MeetingDetailResponse(
            id=meeting.id,
            workspace_id=meeting.workspace_id,
            title=meeting.title,
            status=meeting.status.value,
            source_type=meeting.source_type.value,
            source_app=meeting.source_app,
            source_url=meeting.source_url,
            source_title=meeting.source_title,
            started_at=meeting.started_at,
            ended_at=meeting.ended_at,
            duration_seconds=meeting.duration_seconds,
            raw_audio_retained=meeting.raw_audio_retained,
            last_error_code=meeting.last_error_code,
            created_by_user_id=meeting.created_by_user_id,
            participant_count=participant_count,
        )
    )


@router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Permanently delete a meeting")
async def delete_meeting(
    request: Request,
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    membership: Annotated[WorkspaceMembership, Depends(require_admin)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Removes the meeting's rows, embeddings and stored audio. There is no undo."""
    meeting = await meeting_service.get_meeting_detail(meeting_id, workspace_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    # A live stream writes audio for as long as it runs, which would outlive the delete.
    if meeting.status in (MeetingStatus.RECORDING, MeetingStatus.PAUSED) and meeting.source_type != MeetingSourceType.RECORDING_IMPORT:
        raise HTTPException(status_code=409, detail="This meeting is still recording. Stop the capture, then delete it.")

    try:
        await purge.delete_meeting(
            session,
            storage_service,
            meeting,
            actor_user_id=membership.user_id,
            request_id=request.headers.get("x-request-id") or str(uuid.uuid4()),
        )
    except StorageError as exc:
        raise HTTPException(status_code=503, detail="Storage is unavailable; nothing was deleted. Try again.") from exc
    await asyncio.to_thread(_queue_leftover_purge, meeting_id, workspace_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _queue_leftover_purge(meeting_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    """Look again once any task still running for the meeting must have finished."""
    try:
        purge_leftovers.apply_async((str(meeting_id), str(workspace_id)), countdown=get_settings().task_time_limit_seconds, retry=False)
    except Exception:
        logger.warning("Could not queue the second storage check for deleted meeting %s", meeting_id, exc_info=True)


@router.get("/{meeting_id}/media-url", summary="Get media download URL for a meeting")
async def get_media_url(
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    membership: Annotated[WorkspaceMembership, Depends(require_workspace_member)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, str]:
    meeting = await meeting_service.get_meeting_detail(meeting_id, workspace_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    stmt = (
        select(MediaObject)
        .where(
            MediaObject.meeting_id == meeting_id,
            MediaObject.workspace_id == workspace_id,
            MediaObject.kind.in_([MediaKind.IMPORT, MediaKind.LIVE_AUDIO]),
            MediaObject.deleted_at.is_(None),
        )
        .order_by(MediaObject.created_at.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    media_object = result.scalar_one_or_none()

    if media_object:
        object_key = media_object.object_key
    else:
        # Neither path records a MediaObject row: live capture stores its assembled audio at a fixed key,
        # and an import leaves the uploaded file under the meeting's import prefix.
        object_key = assembled_key(workspace_id, meeting.id)
        if not await storage_service.object_exists(object_key):
            uploads = await storage_service.list_object_keys(import_prefix(workspace_id, meeting.id))
            if not uploads:
                raise HTTPException(status_code=404, detail="No media found for this meeting")
            object_key = uploads[0]

    media_url = await storage_service.generate_presigned_get_url(object_key)
    return {"meeting_id": str(meeting.id), "media_url": media_url}


@router.get("/{meeting_id}/exports/markdown", summary="Export meeting transcript as Markdown")
async def export_markdown(
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    membership: Annotated[WorkspaceMembership, Depends(require_workspace_member)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, str]:
    meeting = await meeting_service.get_meeting_detail(meeting_id, workspace_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    seg_stmt = (
        select(TranscriptSegment)
        .where(TranscriptSegment.meeting_id == meeting_id, TranscriptSegment.is_final.is_(True))
        .order_by(TranscriptSegment.sequence_number, TranscriptSegment.start_time)
    )
    seg_result = await session.execute(seg_stmt)
    segments = list(seg_result.scalars().all())

    ai_stmt = select(ActionItem).where(ActionItem.meeting_id == meeting_id, ActionItem.deleted_at.is_(None))
    ai_result = await session.execute(ai_stmt)
    action_items = list(ai_result.scalars().all())

    dec_stmt = select(Decision).where(Decision.meeting_id == meeting_id, Decision.deleted_at.is_(None))
    dec_result = await session.execute(dec_stmt)
    decisions = list(dec_result.scalars().all())

    from app.models.ai import SummaryVersion

    sv_stmt = (
        select(SummaryVersion)
        .where(SummaryVersion.meeting_id == meeting_id, SummaryVersion.status == "current")
        .order_by(SummaryVersion.version.desc())
        .limit(1)
    )
    sv_result = await session.execute(sv_stmt)
    summary = sv_result.scalar_one_or_none()

    lines: list[str] = []
    lines.append(f"# {meeting.title}")
    lines.append("")
    lines.append("## Metadata")
    lines.append("")
    lines.append(f"- **Status:** {meeting.status.value}")
    lines.append(f"- **Source:** {meeting.source_type.value}")
    if meeting.source_app:
        lines.append(f"- **Source App:** {meeting.source_app.value if hasattr(meeting.source_app, 'value') else meeting.source_app}")
    lines.append(f"- **Started:** {meeting.started_at.isoformat() if meeting.started_at else 'N/A'}")
    if meeting.ended_at:
        lines.append(f"- **Ended:** {meeting.ended_at.isoformat()}")
    if meeting.duration_seconds is not None:
        lines.append(f"- **Duration:** {meeting.duration_seconds}s")
    lines.append("")

    if summary and summary.executive_summary:
        lines.append("## Executive Summary")
        lines.append("")
        lines.append(summary.executive_summary)
        lines.append("")
        if summary.key_points:
            lines.append("### Key Points")
            lines.append("")
            for point in summary.key_points:
                lines.append(f"- {point}")
            lines.append("")

    if action_items:
        lines.append("## Action Items")
        lines.append("")
        for item in action_items:
            assignee = f" ({item.assignee_name})" if item.assignee_name else ""
            due = f" - due {item.due_date.strftime('%Y-%m-%d')}" if item.due_date else ""
            lines.append(f"- [{item.status.value}]{assignee} {item.text}{due}")
        lines.append("")

    if decisions:
        lines.append("## Decisions")
        lines.append("")
        for dec in decisions:
            lines.append(f"### {dec.title}")
            lines.append("")
            lines.append(dec.text)
            if dec.rationale:
                lines.append(f"\n**Rationale:** {dec.rationale}")
            lines.append("")

    if segments:
        lines.append("## Transcript")
        lines.append("")
        for seg in segments:
            start_m, start_s = divmod(int(seg.start_time), 60)
            end_m, end_s = divmod(int(seg.end_time), 60)
            speaker = seg.speaker_name or seg.speaker_label
            lines.append(f"**[{start_m:02d}:{start_s:02d} - {end_m:02d}:{end_s:02d}] {speaker}:** {seg.text}")
            lines.append("")

    markdown_content = "\n".join(lines)
    return {"meeting_id": str(meeting.id), "markdown": markdown_content}


@router.post(
    "/import/presigned-url",
    response_model=PresignedUrlEnvelope,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(demo_meeting_limit(require_member))],
)
async def generate_presigned_url(
    workspace_id: uuid.UUID,
    payload: PresignedUrlRequest,
    membership: Annotated[WorkspaceMembership, Depends(require_member)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
) -> PresignedUrlEnvelope:
    allowed_mime_types = [
        "audio/mpeg",
        "audio/wav",
        "audio/x-m4a",
        "video/mp4",
        "video/webm",
        "audio/webm",
    ]
    if payload.mime_type not in allowed_mime_types:
        raise HTTPException(status_code=422, detail="Unsupported MIME type")

    meeting = await meeting_service.create_meeting(
        workspace_id=workspace_id,
        created_by_user_id=membership.user_id,
        title=payload.title,
        source_type=MeetingSourceType.RECORDING_IMPORT,
        source_app=MeetingSourceApp.IMPORT,
        status=MeetingStatus.RECORDING,
    )

    object_key = f"{import_prefix(workspace_id, meeting.id)}{payload.filename}"

    upload_url = await storage_service.generate_presigned_put_url(
        object_key=object_key,
        mime_type=payload.mime_type,
        expires_in_seconds=900,
    )

    return PresignedUrlEnvelope(
        data=PresignedUrlResponse(
            meeting_id=meeting.id,
            upload_url=upload_url,
            object_key=object_key,
            expires_at=datetime.now(UTC) + timedelta(seconds=900),
            required_headers={"Content-Type": payload.mime_type},
        )
    )


@router.post("/import-complete", response_model=ImportCompleteEnvelope, status_code=status.HTTP_202_ACCEPTED)
async def import_complete(
    workspace_id: uuid.UUID,
    payload: ImportCompleteRequest,
    membership: Annotated[WorkspaceMembership, Depends(require_member)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
) -> ImportCompleteEnvelope:
    meeting = await meeting_service.get_meeting(payload.meeting_id)
    if not meeting or meeting.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Meeting not found")

    # The key comes from the client; only this meeting's own upload may be processed.
    if not payload.object_key.startswith(import_prefix(workspace_id, meeting.id)):
        raise HTTPException(status_code=400, detail="Object does not belong to this import")

    # A repeat call must not queue the pipeline twice.
    if meeting.status != MeetingStatus.RECORDING:
        return ImportCompleteEnvelope(data=ImportCompleteResponse(meeting_id=meeting.id, status=meeting.status.value))

    exists = await storage_service.object_exists(payload.object_key)
    if not exists:
        raise HTTPException(status_code=400, detail="Uploaded file not found in storage")

    meeting.status = MeetingStatus.TRANSCRIBING
    request_processing(meeting, payload.object_key)
    await meeting_service.update_meeting(meeting)
    queued_task_id = await asyncio.to_thread(queue_processing, meeting)
    if queued_task_id:
        await meeting_service.update_meeting(meeting)

    return ImportCompleteEnvelope(
        data=ImportCompleteResponse(
            meeting_id=meeting.id,
            status=MeetingStatus.TRANSCRIBING.value,
            queued_task_id=queued_task_id,
        )
    )


STREAM_SUBPROTOCOL = "meetingmind.v1"
MAX_CHUNK_BYTES = 16_020
MAX_SESSION_MS = 8 * 60 * 60 * 1000
HEARTBEAT_INTERVAL_MS = 15_000
HEARTBEAT_TIMEOUT_SECONDS = 45
MAX_BUFFERED_BYTES = 8 * 1024 * 1024  # close the socket rather than grow memory without bound

WS_CLOSE_UNAUTHORIZED = 4401
WS_CLOSE_UNSUPPORTED_PROTOCOL = 4406


def _stream_url(request: Request, settings: Settings, workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    """Public wss:// URL for the live stream, from config or the proxy's forwarded headers."""
    if settings.public_base_url:
        base = settings.public_base_url.rstrip("/")
        base = "wss://" + base[len("https://") :] if base.startswith("https://") else "ws://" + base.removeprefix("http://")
    else:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
        base = f"{'wss' if proto == 'https' else 'ws'}://{host}"
    return f"{base}{settings.api_v1_prefix}/workspaces/{workspace_id}/meetings/{meeting_id}/stream"


@router.post(
    "/live",
    response_model=LiveMeetingEnvelope,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(demo_meeting_limit(require_contributor_or_extension))],
)
async def create_live_meeting(
    request: Request,
    workspace_id: uuid.UUID,
    payload: LiveMeetingCreate,
    membership: Annotated[WorkspaceMembership, Depends(require_contributor_or_extension)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    tokens: Annotated[StreamTokenService, Depends(get_stream_token_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> LiveMeetingEnvelope:
    try:
        source_type = MeetingSourceType(payload.source_type)
    except ValueError as err:
        raise HTTPException(status_code=422, detail="Unsupported source type") from err

    meeting = await meeting_service.create_meeting(
        workspace_id=workspace_id,
        created_by_user_id=membership.user_id,
        title=payload.source_title or "Live Meeting",
        source_type=source_type,
        source_app=payload.source_app,
        started_at=payload.started_at,
        status=MeetingStatus.RECORDING,
    )

    issued = await tokens.issue(membership.user_id, workspace_id, meeting.id)

    return LiveMeetingEnvelope(
        data=LiveMeetingResponse(
            meeting=MeetingResponse(
                id=meeting.id,
                workspace_id=meeting.workspace_id,
                title=meeting.title,
                status=meeting.status.value,
                source_type=meeting.source_type.value,
                source_app=meeting.source_app,
                started_at=meeting.started_at,
            ),
            stream_url=_stream_url(request, settings, workspace_id, meeting.id),
            stream_token=issued.token,
            stream_token_expires_at=issued.expires_at,
        )
    )


@router.post("/{meeting_id}/stream-token", response_model=StreamTokenRefreshEnvelope)
async def refresh_stream_token(
    request: Request,
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: StreamTokenRefreshRequest,
    membership: Annotated[WorkspaceMembership, Depends(require_contributor_or_extension)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    tokens: Annotated[StreamTokenService, Depends(get_stream_token_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamTokenRefreshEnvelope:
    meeting = await meeting_service.get_meeting(meeting_id)
    if not meeting or meeting.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Meeting not found")

    if meeting.status not in (MeetingStatus.RECORDING, MeetingStatus.PAUSED):
        raise HTTPException(status_code=400, detail="Meeting is not in an active recording state")

    issued = await tokens.issue(membership.user_id, workspace_id, meeting_id)

    return StreamTokenRefreshEnvelope(
        data=StreamTokenRefreshResponse(
            stream_url=_stream_url(request, settings, workspace_id, meeting_id),
            stream_token=issued.token,
            expires_at=issued.expires_at,
        )
    )


@router.post("/{meeting_id}/end", response_model=EndMeetingEnvelope)
async def end_meeting(
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: EndMeetingRequest,
    membership: Annotated[WorkspaceMembership, Depends(require_contributor_or_extension)],
    meeting_service: Annotated[MeetingService, Depends(get_meeting_service)],
    storage_service: Annotated[StorageService, Depends(get_storage_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> EndMeetingEnvelope:
    """Finalize a live meeting and queue processing. Idempotent: a repeat call queues nothing.

    A capture too short to hold anything is deleted and answered with status "discarded".
    """
    meeting = await meeting_service.get_meeting(meeting_id)
    if not meeting or meeting.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Meeting not found")

    queued_task_id: str | None = None
    if meeting.status in (MeetingStatus.RECORDING, MeetingStatus.PAUSED):
        ended_at = payload.ended_at or datetime.now(UTC)
        if purge.is_too_short(meeting, ended_at, settings.min_capture_seconds):
            try:
                await purge.delete_meeting(session, storage_service, meeting, actor_user_id=membership.user_id, request_id="short-capture")
            except StorageError as exc:
                raise HTTPException(status_code=503, detail="Storage is unavailable. Try Stop again.") from exc
            # The stream may still be flushing its last part.
            await asyncio.to_thread(_queue_leftover_purge, meeting_id, workspace_id)
            return EndMeetingEnvelope(data=EndMeetingResponse(meeting_id=meeting_id, status="discarded", ended_at=ended_at))
        meeting.ended_at = ended_at
        meeting.status = MeetingStatus.TRANSCRIBING
        # Saved before queueing: if the broker is down, the sweeper queues it later.
        request_processing(meeting)
        await meeting_service.update_meeting(meeting)

    if meeting.status == MeetingStatus.TRANSCRIBING and awaiting_queue(meeting):
        queued_task_id = await asyncio.to_thread(queue_processing, meeting)
        if queued_task_id:
            await meeting_service.update_meeting(meeting)

    return EndMeetingEnvelope(
        data=EndMeetingResponse(
            meeting_id=meeting.id,
            status=meeting.status.value,
            ended_at=meeting.ended_at,
            queued_task_id=queued_task_id,
        )
    )


def _subprotocol_token(websocket: WebSocket, marker: str) -> str | None:
    """Return the token offered as ``Sec-WebSocket-Protocol: <marker>, <token>`` (never a query string)."""
    offered = [p.strip() for p in websocket.scope.get("subprotocols", [])]
    if len(offered) == 2 and offered[0] == marker:
        return offered[1]
    return None


@router.websocket("/{meeting_id}/stream")
async def meeting_stream(
    websocket: WebSocket,
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    tokens: Annotated[StreamTokenService, Depends(get_stream_token_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    token = _subprotocol_token(websocket, STREAM_SUBPROTOCOL)
    if token is None or await tokens.consume(token, workspace_id, meeting_id) is None:
        await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
        return
    await websocket.accept(subprotocol=STREAM_SUBPROTOCOL)

    hello = await websocket.receive_json()
    if hello.get("type") != "stream_hello" or str(hello.get("protocol_version", "")).split(".")[0] != "1":
        await websocket.close(code=WS_CLOSE_UNSUPPORTED_PROTOCOL)
        return
    resume = hello.get("resume_from_sequence", 0)
    resume = resume if isinstance(resume, int) and resume >= 0 else 0

    writer = LiveAudioWriter(StorageService(settings), workspace_id, meeting_id, resume_from_sequence=resume)
    send_lock = asyncio.Lock()
    last_rx = asyncio.get_running_loop().time()

    async def send(message: dict[str, object]) -> None:
        async with send_lock:
            await websocket.send_json(message)

    await send(
        {
            "type": "stream_ready",
            "protocol_version": "1.0",
            "meeting_id": str(meeting_id),
            "highest_contiguous_sequence": writer.highest_contiguous,
            "heartbeat_interval_ms": HEARTBEAT_INTERVAL_MS,
            "max_chunk_bytes": MAX_CHUNK_BYTES,
            "max_session_duration_ms": MAX_SESSION_MS,
        }
    )

    async def flusher() -> None:
        """Persist buffered audio on a timer and acknowledge only what is stored."""
        last_acked = writer.highest_contiguous
        while True:
            await asyncio.sleep(settings.live_audio_flush_seconds)
            if asyncio.get_running_loop().time() - last_rx > HEARTBEAT_TIMEOUT_SECONDS:
                await websocket.close(code=1001)
                return
            try:
                highest = await writer.flush()
            except StorageError:
                logger.warning("Live audio flush failed for meeting %s; will retry", meeting_id)
                if writer.pending_bytes > MAX_BUFFERED_BYTES:
                    await websocket.close(code=1011)
                    return
                continue
            if highest != last_acked:
                last_acked = highest
                await send({"type": "audio_ack", "highest_contiguous_sequence": highest, "received_at": datetime.now(UTC).isoformat()})

    flush_task = asyncio.create_task(flusher())
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            last_rx = asyncio.get_running_loop().time()
            if message.get("bytes") is not None:
                data: bytes = message["bytes"]
                if len(data) > MAX_CHUNK_BYTES:
                    await websocket.close(code=1009)
                    break
                try:
                    writer.add(parse_frame(data))
                except FrameError:
                    await websocket.close(code=1003)
                    break
            elif message.get("text") is not None:
                try:
                    control = json.loads(message["text"])
                except ValueError:
                    continue
                if isinstance(control, dict) and control.get("type") == "ping":
                    await send({"type": "pong", "nonce": control.get("nonce")})
                elif isinstance(control, dict) and control.get("type") == "audio_gap":
                    if writer.skip(control.get("from_sequence"), control.get("to_sequence")):
                        logger.warning("Client reported lost audio for meeting %s", meeting_id)
    except WebSocketDisconnect:
        pass
    finally:
        flush_task.cancel()
        # Persist whatever arrived before the disconnect. Processing starts only when the client
        # calls POST .../end, so a network drop followed by a reconnect does not split the meeting.
        try:
            await writer.flush()
        except StorageError:
            logger.error("Final live audio flush failed for meeting %s", meeting_id)
