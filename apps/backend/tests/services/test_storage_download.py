from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.services.storage import StorageService


class FakeBody:
    """Like aiobotocore's StreamingBody: entering it yields a raw response whose read() takes no size."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self, amt: int | None = None) -> bytes:
        chunk, self._data = self._data[:amt], self._data[amt:] if amt else b""
        return chunk

    async def __aenter__(self) -> object:
        class RawResponse:
            async def read(self) -> bytes:
                raise AssertionError("chunked reads must go through the StreamingBody")

        return RawResponse()

    async def __aexit__(self, *args: Any) -> None:
        return None


async def test_download_to_path_streams_in_chunks(tmp_path: Path) -> None:
    data = b"x" * (3 * 1024 * 1024 + 5)

    class Client:
        async def get_object(self, **kwargs: Any) -> dict[str, Any]:
            return {"Body": FakeBody(data)}

    @asynccontextmanager
    async def create_client(**kwargs: Any):
        yield Client()

    storage = StorageService(Settings())
    storage._session.create_client = create_client  # type: ignore[method-assign]
    destination = tmp_path / "audio.wav"
    await storage.download_to_path("any/key.wav", str(destination))
    assert destination.read_bytes() == data
