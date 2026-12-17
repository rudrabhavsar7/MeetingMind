from __future__ import annotations

import uuid

import pytest

from app.services.stream_tokens import InMemoryTokenStore, StreamTokenService

USER, WORKSPACE, MEETING = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


@pytest.fixture
def service() -> StreamTokenService:
    return StreamTokenService(InMemoryTokenStore(), ttl_seconds=900)


async def test_issued_token_validates_for_its_meeting(service: StreamTokenService) -> None:
    issued = await service.issue(USER, WORKSPACE, MEETING)
    claims = await service.consume(issued.token, WORKSPACE, MEETING)
    assert claims is not None
    assert (claims.user_id, claims.workspace_id, claims.meeting_id) == (USER, WORKSPACE, MEETING)


async def test_token_is_single_use(service: StreamTokenService) -> None:
    issued = await service.issue(USER, WORKSPACE, MEETING)
    assert await service.consume(issued.token, WORKSPACE, MEETING) is not None
    assert await service.consume(issued.token, WORKSPACE, MEETING) is None


async def test_token_is_scoped_to_meeting_and_workspace(service: StreamTokenService) -> None:
    other_meeting = await service.issue(USER, WORKSPACE, MEETING)
    assert await service.consume(other_meeting.token, WORKSPACE, uuid.uuid4()) is None
    other_workspace = await service.issue(USER, WORKSPACE, MEETING)
    assert await service.consume(other_workspace.token, uuid.uuid4(), MEETING) is None


async def test_unknown_token_is_rejected(service: StreamTokenService) -> None:
    assert await service.consume("not-a-real-token", WORKSPACE, MEETING) is None


async def test_expired_token_is_rejected() -> None:
    service = StreamTokenService(InMemoryTokenStore(), ttl_seconds=-1)
    issued = await service.issue(USER, WORKSPACE, MEETING)
    assert await service.consume(issued.token, WORKSPACE, MEETING) is None


async def test_tokens_are_not_stored_in_plaintext() -> None:
    store = InMemoryTokenStore()
    issued = await StreamTokenService(store).issue(USER, WORKSPACE, MEETING)
    assert all(issued.token not in key for key in store._data)
