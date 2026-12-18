"""Recording playback: the URL must work in a browser and point at the stored audio."""

import uuid
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app.api.v1 import meetings
from app.core.config import get_settings
from app.services.storage import StorageService


async def test_download_url_is_signed_for_the_public_origin() -> None:
    settings = get_settings().model_copy(
        update={
            "storage_endpoint": "http://minio:9000",
            "storage_public_endpoint": "http://localhost",
            "storage_bucket": "meetingmind",
            "storage_access_key": "test-access",
            "storage_secret_key": SecretStr("test-secret"),
        }
    )

    url = urlsplit(await StorageService(settings).generate_presigned_get_url("workspaces/w/audio.wav"))

    assert (url.scheme, url.netloc, url.path) == ("http", "localhost", "/meetingmind/workspaces/w/audio.wav")
    assert "X-Amz-Signature=" in url.query


class FakeStorage:
    def __init__(self, existing: set[str]) -> None:
        self.existing = existing

    async def object_exists(self, object_key: str) -> bool:
        return object_key in self.existing

    async def list_object_keys(self, prefix: str) -> list[str]:
        return sorted(key for key in self.existing if key.startswith(prefix))

    async def generate_presigned_get_url(self, object_key: str) -> str:
        return f"signed:{object_key}"


async def call_media_url(existing: set[str], workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> dict[str, str]:
    async def get_meeting_detail(_meeting_id: uuid.UUID, _workspace_id: uuid.UUID) -> Any:
        return SimpleNamespace(id=meeting_id)

    async def execute(_statement: Any) -> Any:
        return SimpleNamespace(scalar_one_or_none=lambda: None)  # no MediaObject row

    return await meetings.get_media_url(
        workspace_id=workspace_id,
        meeting_id=meeting_id,
        membership=None,  # type: ignore[arg-type]
        meeting_service=SimpleNamespace(get_meeting_detail=get_meeting_detail),  # type: ignore[arg-type]
        storage_service=FakeStorage(existing),  # type: ignore[arg-type]
        session=SimpleNamespace(execute=execute),  # type: ignore[arg-type]
    )


async def test_live_meeting_uses_the_assembled_audio() -> None:
    workspace_id, meeting_id = uuid.uuid4(), uuid.uuid4()
    key = f"workspaces/{workspace_id}/meetings/{meeting_id}/live/audio.wav"

    result = await call_media_url({key}, workspace_id, meeting_id)

    assert result["media_url"] == f"signed:{key}"


async def test_meeting_without_audio_is_404() -> None:
    with pytest.raises(HTTPException) as error:
        await call_media_url(set(), uuid.uuid4(), uuid.uuid4())

    assert error.value.status_code == 404


async def test_imported_meeting_uses_the_uploaded_file() -> None:
    workspace_id, meeting_id = uuid.uuid4(), uuid.uuid4()
    key = f"workspaces/{workspace_id}/meetings/{meeting_id}/imports/call.mp3"

    result = await call_media_url({key}, workspace_id, meeting_id)

    assert result["media_url"] == f"signed:{key}"
