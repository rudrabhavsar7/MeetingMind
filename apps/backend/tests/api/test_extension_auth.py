from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.api.extension_auth import require_member_or_extension
from app.core.config import Settings
from app.services.auth import InvalidAccessTokenError

WS, OTHER_WS, USER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def scalar(value: Any) -> MagicMock:
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def make_db(extension_session: Any, membership: Any, user: Any = None) -> AsyncMock:
    """First execute() looks up the extension session, the second the membership."""
    db = AsyncMock()
    db.execute.side_effect = [scalar(extension_session), scalar(membership)]
    db.get.return_value = user or SimpleNamespace(id=USER, is_active=True, deleted_at=None)
    return db


def auth_service(*, jwt_user: Any = None) -> AsyncMock:
    service = AsyncMock()
    if jwt_user is None:
        service.get_current_user.side_effect = InvalidAccessTokenError("bad")
    else:
        service.get_current_user.return_value = jwt_user
    return service


def creds(token: str = "tok") -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


async def call(db: AsyncMock, service: AsyncMock, workspace_id: uuid.UUID = WS, credentials: Any = None) -> Any:
    request = MagicMock(method="POST")
    return await require_member_or_extension(workspace_id, credentials or creds(), service, db, request, Settings())


async def test_valid_extension_token_returns_membership() -> None:
    membership = SimpleNamespace(user_id=USER, workspace_id=WS)
    ext = SimpleNamespace(user_id=USER, workspace_id=WS)
    assert await call(make_db(ext, membership), auth_service()) is membership


async def test_unknown_or_expired_or_revoked_extension_token_is_401() -> None:
    # The query already filters revoked/expired rows, so "no row" covers all three.
    with pytest.raises(HTTPException) as exc:
        await call(make_db(None, None), auth_service())
    assert exc.value.status_code == 401


async def test_extension_token_is_rejected_for_a_different_workspace() -> None:
    ext = SimpleNamespace(user_id=USER, workspace_id=OTHER_WS)
    with pytest.raises(HTTPException) as exc:
        await call(make_db(ext, SimpleNamespace()), auth_service())
    assert exc.value.status_code == 403


async def test_extension_user_must_still_be_a_member() -> None:
    ext = SimpleNamespace(user_id=USER, workspace_id=WS)
    with pytest.raises(HTTPException) as exc:
        await call(make_db(ext, None), auth_service())
    assert exc.value.status_code == 403


async def test_deactivated_user_cannot_use_extension_token() -> None:
    ext = SimpleNamespace(user_id=USER, workspace_id=WS)
    inactive = SimpleNamespace(id=USER, is_active=False, deleted_at=None)
    with pytest.raises(HTTPException) as exc:
        await call(make_db(ext, SimpleNamespace(), user=inactive), auth_service())
    assert exc.value.status_code == 401


async def test_regular_access_token_still_works() -> None:
    membership = SimpleNamespace(user_id=USER, workspace_id=WS)
    db = AsyncMock()
    db.execute.side_effect = [scalar(membership)]
    user = SimpleNamespace(id=USER)
    assert await call(db, auth_service(jwt_user=user)) is membership


async def test_missing_bearer_token_is_401() -> None:
    with pytest.raises(HTTPException) as exc:
        await require_member_or_extension(WS, None, auth_service(), AsyncMock(), MagicMock(), Settings())
    assert exc.value.status_code == 401
