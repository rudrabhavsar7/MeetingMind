"""Recording import: a browser-reachable upload URL, a scoped object key and the full pipeline."""

import uuid
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app.api.v1 import meetings
from app.core.config import get_settings
from app.models.enums import MeetingSourceApp, MeetingSourceType, MeetingStatus
from app.schemas.meeting import ImportCompleteRequest, PresignedUrlRequest
from app.services.storage import StorageService
from app.tasks import pipeline

WORKSPACE = uuid.uuid4()
MEETING = uuid.uuid4()
KEY = f"workspaces/{WORKSPACE}/meetings/{MEETING}/imports/call.mp3"


async def test_upload_url_is_signed_for_the_public_origin() -> None:
    settings = get_settings().model_copy(
        update={
            "storage_endpoint": "http://minio:9000",
            "storage_public_endpoint": "http://localhost",
            "storage_bucket": "meetingmind",
            "storage_access_key": "test-access",
            "storage_secret_key": SecretStr("test-secret"),
        }
    )

    url = urlsplit(await StorageService(settings).generate_presigned_put_url(KEY, "audio/mpeg"))

    assert (url.netloc, url.path) == ("localhost", f"/meetingmind/{KEY}")
    assert "X-Amz-Signature=" in url.query


async def test_imported_meeting_uses_values_the_database_accepts() -> None:
    created: dict[str, Any] = {}

    async def create_meeting(**values: Any) -> Any:
        created.update(values)
        return SimpleNamespace(id=MEETING)

    async def sign(**_: Any) -> str:
        return "http://localhost/signed"

    await meetings.generate_presigned_url(
        workspace_id=WORKSPACE,
        payload=PresignedUrlRequest(filename="call.mp3", mime_type="audio/mpeg", file_size_bytes=10, title="Call"),
        membership=SimpleNamespace(user_id=uuid.uuid4()),  # type: ignore[arg-type]
        meeting_service=SimpleNamespace(create_meeting=create_meeting),  # type: ignore[arg-type]
        storage_service=SimpleNamespace(generate_presigned_put_url=sign),  # type: ignore[arg-type]
    )

    assert created["source_type"] is MeetingSourceType.RECORDING_IMPORT
    assert created["source_app"] in list(MeetingSourceApp)


async def complete_import(meeting: Any, object_key: str) -> Any:
    async def get_meeting(_meeting_id: uuid.UUID) -> Any:
        return meeting

    async def update_meeting(updated: Any) -> Any:
        return updated

    async def object_exists(_key: str) -> bool:
        return True

    return await meetings.import_complete(
        workspace_id=WORKSPACE,
        payload=ImportCompleteRequest(meeting_id=MEETING, object_key=object_key),
        membership=None,  # type: ignore[arg-type]
        meeting_service=SimpleNamespace(get_meeting=get_meeting, update_meeting=update_meeting),  # type: ignore[arg-type]
        storage_service=SimpleNamespace(object_exists=object_exists),  # type: ignore[arg-type]
    )


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    calls: list[tuple[str, str, str]] = []

    def build(*args: str) -> Any:
        calls.append(args)  # type: ignore[arg-type]
        return SimpleNamespace(apply_async=lambda: SimpleNamespace(id="task-1"))

    monkeypatch.setattr(pipeline, "build_processing_chain", build)
    return calls


def new_meeting() -> SimpleNamespace:
    return SimpleNamespace(id=MEETING, workspace_id=WORKSPACE, status=MeetingStatus.RECORDING, processing_queued_at=None)


async def test_import_runs_the_whole_pipeline_once(queued: list[tuple[str, str, str]]) -> None:
    meeting = new_meeting()

    first = await complete_import(meeting, KEY)
    second = await complete_import(meeting, KEY)

    assert queued == [(str(MEETING), str(WORKSPACE), KEY)]
    assert (first.data.queued_task_id, second.data.queued_task_id) == ("task-1", None)


async def test_import_is_saved_for_the_sweeper_when_the_broker_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*_: str) -> Any:
        raise ConnectionError("broker is down")

    monkeypatch.setattr(pipeline, "build_processing_chain", unreachable)
    meeting = new_meeting()

    response = await complete_import(meeting, KEY)

    assert response.data.queued_task_id is None
    assert (meeting.status, meeting.processing_input_key) == (MeetingStatus.TRANSCRIBING, KEY)
    assert meeting.processing_requested_at is not None
    assert meeting.processing_queued_at is None


@pytest.mark.parametrize(
    "object_key",
    [
        f"workspaces/{uuid.uuid4()}/meetings/{MEETING}/imports/call.mp3",  # another workspace
        f"workspaces/{WORKSPACE}/meetings/{uuid.uuid4()}/imports/call.mp3",  # another meeting
        f"workspaces/{WORKSPACE}/meetings/{MEETING}/live/audio.wav",
    ],
)
async def test_import_rejects_objects_outside_the_meeting(object_key: str, queued: list[tuple[str, str, str]]) -> None:
    with pytest.raises(HTTPException) as error:
        await complete_import(new_meeting(), object_key)

    assert error.value.status_code == 400
    assert queued == []
