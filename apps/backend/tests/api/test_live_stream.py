from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.extension_auth import require_member_or_extension
from app.api.v1.meetings import get_meeting_service
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.enums import MeetingStatus, WorkspaceRole
from app.services.live_audio import BYTES_PER_MS, HEADER, parse_frame, part_key
from app.services.storage import StorageError
from app.services.stream_tokens import InMemoryTokenStore, StreamTokenService, get_stream_token_service

WS_ID, MEETING_ID, USER_ID = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
URL = f"/api/v1/workspaces/{WS_ID}/meetings/{MEETING_ID}/stream"


class FakeStorage:
    """Stands in for StorageService inside the WebSocket handler."""

    objects: dict[str, bytes] = {}
    fail = False

    def __init__(self, settings: Settings) -> None:
        pass

    async def put_object_bytes(self, object_key: str, data: bytes, content_type: str = "") -> None:
        if FakeStorage.fail:
            raise StorageError("down")
        FakeStorage.objects[object_key] = data


def audio_frame(sequence: int, start_ms: int, ms: int = 500) -> bytes:
    pcm = b"\x01\x00" * (ms * BYTES_PER_MS // 2)
    return HEADER.pack(b"MM01", sequence, start_ms, ms, 0) + pcm


def hello(**extra: object) -> dict[str, object]:
    return {"type": "stream_hello", "protocol_version": "1.0", "client_instance_id": str(uuid.uuid4()), **extra}


@pytest.fixture
def tokens() -> StreamTokenService:
    return StreamTokenService(InMemoryTokenStore())


@pytest.fixture
def client(tokens: StreamTokenService) -> Generator[TestClient, None, None]:
    FakeStorage.objects = {}
    FakeStorage.fail = False
    app = create_app()
    app.dependency_overrides[get_stream_token_service] = lambda: tokens
    app.dependency_overrides[get_settings] = lambda: Settings(live_audio_flush_seconds=0.05)
    with patch("app.api.v1.meetings.StorageService", FakeStorage), TestClient(app) as test_client:
        yield test_client


async def token_for(tokens: StreamTokenService, meeting_id: uuid.UUID = MEETING_ID) -> str:
    return (await tokens.issue(USER_ID, WS_ID, meeting_id)).token


def test_stream_without_token_is_rejected(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(URL):
        pass
    assert exc.value.code == 4401


def test_stream_with_unknown_token_is_rejected(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(URL, subprotocols=["meetingmind.v1", "forged"]):
        pass
    assert exc.value.code == 4401


def test_token_in_query_string_is_not_accepted(client: TestClient, tokens: StreamTokenService) -> None:
    import asyncio

    token = asyncio.run(token_for(tokens))
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(f"{URL}?token={token}"):
        pass
    assert exc.value.code == 4401


async def test_token_for_another_meeting_is_rejected(client: TestClient, tokens: StreamTokenService) -> None:
    token = await token_for(tokens, uuid.uuid4())
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]):
        pass
    assert exc.value.code == 4401


async def test_token_cannot_be_reused(client: TestClient, tokens: StreamTokenService) -> None:
    token = await token_for(tokens)
    with client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]) as ws:
        ws.send_json(hello())
        assert ws.receive_json()["type"] == "stream_ready"
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]):
        pass
    assert exc.value.code == 4401


async def test_unsupported_protocol_version_closes_4406(client: TestClient, tokens: StreamTokenService) -> None:
    token = await token_for(tokens)
    with client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]) as ws:
        ws.send_json({**hello(), "protocol_version": "2.0"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 4406


async def test_audio_is_stored_then_acknowledged(client: TestClient, tokens: StreamTokenService) -> None:
    token = await token_for(tokens)
    with client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]) as ws:
        assert ws.accepted_subprotocol == "meetingmind.v1"
        ws.send_json(hello())
        ready = ws.receive_json()
        assert ready["type"] == "stream_ready"
        assert ready["highest_contiguous_sequence"] == -1
        assert ready["max_chunk_bytes"] == 16020

        for seq in range(3):
            ws.send_bytes(audio_frame(seq, seq * 500))
        ack = ws.receive_json()
        while ack["highest_contiguous_sequence"] < 2:
            ack = ws.receive_json()

        # The ack only appears after the audio is in storage.
        stored = FakeStorage.objects[part_key(WS_ID, MEETING_ID, 0)]
        assert len(stored) == 3 * 500 * BYTES_PER_MS

        ws.send_json({"type": "ping", "nonce": "n-1"})
        assert ws.receive_json() == {"type": "pong", "nonce": "n-1"}


async def test_duplicate_replayed_frames_are_idempotent(client: TestClient, tokens: StreamTokenService) -> None:
    token = await token_for(tokens)
    with client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]) as ws:
        ws.send_json(hello())
        ws.receive_json()
        ws.send_bytes(audio_frame(0, 0))
        ws.send_bytes(audio_frame(0, 0))  # replay
        ack = ws.receive_json()
        assert ack["highest_contiguous_sequence"] == 0
    assert len(FakeStorage.objects) == 1
    assert len(FakeStorage.objects[part_key(WS_ID, MEETING_ID, 0)]) == 500 * BYTES_PER_MS


async def test_storage_outage_means_no_ack(client: TestClient, tokens: StreamTokenService) -> None:
    FakeStorage.fail = True
    token = await token_for(tokens)
    with client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]) as ws:
        ws.send_json(hello())
        ws.receive_json()
        ws.send_bytes(audio_frame(0, 0))
        # Nothing may be acknowledged while storage is down; ping/pong still works.
        ws.send_json({"type": "ping", "nonce": "x"})
        assert ws.receive_json()["type"] == "pong"
        FakeStorage.fail = False
        ack = ws.receive_json()
        assert ack["highest_contiguous_sequence"] == 0


async def test_malformed_frame_closes_connection(client: TestClient, tokens: StreamTokenService) -> None:
    token = await token_for(tokens)
    with client.websocket_connect(URL, subprotocols=["meetingmind.v1", token]) as ws:
        ws.send_json(hello())
        ws.receive_json()
        ws.send_bytes(b"MM01-too-short")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 1003


def test_parse_matches_test_helper() -> None:
    frame = parse_frame(audio_frame(4, 2000))
    assert (frame.sequence, frame.start_ms, frame.duration_ms) == (4, 2000, 500)


# ---------------------------------------------------------------- POST /end


class FakeMeetingService:
    def __init__(self, status: MeetingStatus) -> None:
        a_minute_ago = datetime.now(UTC) - timedelta(minutes=1)  # long enough not to be discarded
        self.meeting = SimpleNamespace(
            id=MEETING_ID,
            workspace_id=WS_ID,
            status=status,
            ended_at=None,
            source_type=None,
            started_at=a_minute_ago,
            created_at=a_minute_ago,
        )

    async def get_meeting(self, meeting_id: uuid.UUID) -> SimpleNamespace | None:
        return self.meeting if meeting_id == MEETING_ID else None

    async def update_meeting(self, meeting: SimpleNamespace) -> SimpleNamespace:
        return meeting


def end_client(status: MeetingStatus) -> tuple[TestClient, FakeMeetingService]:
    service = FakeMeetingService(status)
    app = create_app()
    app.dependency_overrides[get_meeting_service] = lambda: service
    app.dependency_overrides[require_member_or_extension] = lambda: SimpleNamespace(
        user_id=USER_ID, workspace_id=WS_ID, role=WorkspaceRole.MEMBER
    )
    return TestClient(app), service


END_URL = f"/api/v1/workspaces/{WS_ID}/meetings/{MEETING_ID}/end"


def test_end_queues_processing_exactly_once() -> None:
    client, service = end_client(MeetingStatus.RECORDING)
    chain = MagicMock()
    chain.apply_async.return_value = SimpleNamespace(id="task-1")
    with patch("app.tasks.pipeline.build_live_processing_chain", return_value=chain) as build:
        first = client.post(END_URL, json={"ended_at": datetime.now(UTC).isoformat(), "reason": "user_stopped"})
        second = client.post(END_URL, json={})

    assert first.status_code == 200
    assert first.json()["data"]["status"] == "transcribing"
    assert first.json()["data"]["queued_task_id"] == "task-1"
    assert service.meeting.ended_at is not None
    assert second.status_code == 200
    assert second.json()["data"]["queued_task_id"] is None  # idempotent: no second pipeline
    build.assert_called_once_with(str(MEETING_ID), str(WS_ID))


def test_end_keeps_the_request_when_the_broker_is_down() -> None:
    client, service = end_client(MeetingStatus.RECORDING)
    broken, working = MagicMock(), MagicMock()
    broken.apply_async.side_effect = ConnectionError("broker is down")
    working.apply_async.return_value = SimpleNamespace(id="task-2")

    with patch("app.tasks.pipeline.build_live_processing_chain", return_value=broken):
        first = client.post(END_URL, json={})
    assert first.status_code == 200
    assert first.json()["data"]["queued_task_id"] is None
    assert service.meeting.processing_requested_at is not None

    with patch("app.tasks.pipeline.build_live_processing_chain", return_value=working):
        second = client.post(END_URL, json={})
    assert second.json()["data"]["queued_task_id"] == "task-2"


def test_end_unknown_meeting_is_404() -> None:
    client, _ = end_client(MeetingStatus.RECORDING)
    response = client.post(f"/api/v1/workspaces/{WS_ID}/meetings/{uuid.uuid4()}/end", json={})
    assert response.status_code == 404


def test_end_requires_authentication() -> None:
    response = TestClient(create_app()).post(END_URL, json={})
    assert response.status_code == 401


# ------------------------------------------------- pipeline-events WebSocket auth

EVENTS_URL = f"/api/v1/workspaces/{WS_ID}/meetings/{MEETING_ID}/pipeline-events"


def events_client(*, jwt_ok: bool, member: bool) -> TestClient:
    from app.api.v1.auth import get_auth_service
    from app.db.session import get_db_session
    from app.services.auth import InvalidAccessTokenError

    service = MagicMock()
    if jwt_ok:

        async def current_user(token: str) -> SimpleNamespace:
            return SimpleNamespace(id=USER_ID)

        service.get_current_user = current_user
    else:

        async def reject(token: str) -> None:
            raise InvalidAccessTokenError("bad")

        service.get_current_user = reject

    result = MagicMock()
    result.scalar_one_or_none.return_value = SimpleNamespace() if member else None

    async def session() -> AsyncMock:
        db = AsyncMock()
        db.execute.return_value = result
        return db

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: service
    app.dependency_overrides[get_db_session] = session
    return TestClient(app)


def test_pipeline_events_reject_query_string_token() -> None:
    client = events_client(jwt_ok=True, member=True)
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(f"{EVENTS_URL}?token=abc"):
        pass
    assert exc.value.code == 4401


def test_pipeline_events_reject_invalid_token() -> None:
    client = events_client(jwt_ok=False, member=True)
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(EVENTS_URL, subprotocols=["meetingmind.auth.v1", "nope"]):
        pass
    assert exc.value.code == 4401


def test_pipeline_events_reject_non_members() -> None:
    client = events_client(jwt_ok=True, member=False)
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(EVENTS_URL, subprotocols=["meetingmind.auth.v1", "jwt"]):
        pass
    assert exc.value.code == 4403


def test_pipeline_events_authenticated_member_is_connected() -> None:
    from app.services.pipeline_events import InMemoryPipelineBroadcaster

    client = events_client(jwt_ok=True, member=True)
    with patch("app.api.v1.pipeline_events.get_pipeline_broadcaster", return_value=InMemoryPipelineBroadcaster()):
        with client.websocket_connect(EVENTS_URL, subprotocols=["meetingmind.auth.v1", "jwt"]) as ws:
            assert ws.accepted_subprotocol == "meetingmind.auth.v1"
            assert ws.receive_json() == {
                "type": "connected",
                "meeting_id": str(MEETING_ID),
                "message": "Pipeline event stream connected",
            }
