"""Authentication for endpoints the Chrome extension calls with its own session token.

The extension never holds the user's access JWT while capturing; it holds an opaque, revocable,
workspace-scoped extension session token (``POST /extension/connect``, max 8 h). Endpoints that the
extension uses during capture accept either that token or a normal access token.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Path, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.demo_guard import forbid_demo_viewer_writes
from app.api.v1.auth import bearer_scheme, get_auth_service
from app.core.config import Settings, get_settings
from app.core.security import hash_opaque_token
from app.db.session import get_db_session
from app.models.auth import ExtensionSession
from app.models.enums import WorkspaceRole
from app.models.user import User
from app.models.workspace import WorkspaceMembership
from app.services.auth import AuthService, InvalidAccessTokenError


async def _user_from_extension_token(db: AsyncSession, token: str) -> tuple[User, uuid.UUID] | None:
    result = await db.execute(
        select(ExtensionSession).where(
            ExtensionSession.token_hash == hash_opaque_token(token),
            ExtensionSession.revoked_at.is_(None),
            ExtensionSession.expires_at > datetime.now(UTC),
        )
    )
    session = result.scalar_one_or_none()
    if session is None:
        return None
    user = await db.get(User, session.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        return None
    return user, session.workspace_id


async def require_member_or_extension(
    workspace_id: Annotated[uuid.UUID, Path(...)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> WorkspaceMembership:
    """Return the caller's workspace membership, authenticating by access token or extension token."""
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    token = credentials.credentials

    user: User | None = None
    try:
        user = await auth_service.get_current_user(token)
    except InvalidAccessTokenError:
        extension = await _user_from_extension_token(db, token)
        if extension is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token") from None
        user, session_workspace_id = extension
        if session_workspace_id != workspace_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Extension session is not valid for this workspace") from None

    forbid_demo_viewer_writes(request, user, settings)
    result = await db.execute(
        select(WorkspaceMembership).where(
            WorkspaceMembership.user_id == user.id,
            WorkspaceMembership.workspace_id == workspace_id,
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this workspace")
    return membership


async def require_contributor_or_extension(
    membership: Annotated[WorkspaceMembership, Depends(require_member_or_extension)],
) -> WorkspaceMembership:
    """Capturing needs the member role or higher, whichever way the caller signed in."""
    if membership.role == WorkspaceRole.VIEWER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    return membership
