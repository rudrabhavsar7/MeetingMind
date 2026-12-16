from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.auth import get_auth_service
from app.db.session import get_db_session
from app.models.workspace import WorkspaceMembership
from app.services.auth import AuthService, InvalidAccessTokenError
from app.services.pipeline_events import get_pipeline_broadcaster

logger = logging.getLogger(__name__)

router = APIRouter()

AUTH_SUBPROTOCOL = "meetingmind.auth.v1"
WS_CLOSE_UNAUTHORIZED = 4401
WS_CLOSE_FORBIDDEN = 4403
HEARTBEAT_SECONDS = 30.0


@router.websocket("/{meeting_id}/pipeline-events")
async def pipeline_events_ws(
    websocket: WebSocket,
    workspace_id: uuid.UUID,
    meeting_id: uuid.UUID,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    # The access token travels as `Sec-WebSocket-Protocol: meetingmind.auth.v1, <jwt>`, never in the URL.
    offered = [p.strip() for p in websocket.scope.get("subprotocols", [])]
    if len(offered) != 2 or offered[0] != AUTH_SUBPROTOCOL:
        await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
        return
    try:
        user = await auth_service.get_current_user(offered[1])
    except InvalidAccessTokenError:
        await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
        return
    membership = await db.execute(
        select(WorkspaceMembership).where(
            WorkspaceMembership.user_id == user.id,
            WorkspaceMembership.workspace_id == workspace_id,
        )
    )
    if membership.scalar_one_or_none() is None:
        await websocket.close(code=WS_CLOSE_FORBIDDEN)
        return

    await websocket.accept(subprotocol=AUTH_SUBPROTOCOL)

    broadcaster = get_pipeline_broadcaster()
    subscription = await broadcaster.subscribe(str(meeting_id))

    try:
        await websocket.send_json(
            {
                "type": "connected",
                "meeting_id": str(meeting_id),
                "message": "Pipeline event stream connected",
            }
        )

        while True:
            try:
                event = await asyncio.wait_for(subscription.get(), timeout=HEARTBEAT_SECONDS)
                await websocket.send_json(event)
            except TimeoutError:
                await websocket.send_json({"type": "heartbeat"})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.warning("Pipeline events WS error: %s", e)
    finally:
        await broadcaster.unsubscribe(str(meeting_id), subscription)
