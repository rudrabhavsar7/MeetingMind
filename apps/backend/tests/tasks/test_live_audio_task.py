from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from app.services.storage import StorageService
from app.tasks.live_audio import finalize_live_audio


def test_finalize_leaves_the_worker_with_a_usable_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """The next task in the same worker process calls asyncio.get_event_loop()."""

    async def list_keys(self: StorageService, prefix: str) -> list[str]:
        return [f"{prefix}000000000000.pcm"]

    async def get_bytes(self: StorageService, key: str) -> bytes:
        return b"\x00\x00" * 8000

    async def upload(self: StorageService, *args: Any) -> None:
        return None

    monkeypatch.setattr(StorageService, "list_object_keys", list_keys)
    monkeypatch.setattr(StorageService, "get_object_bytes", get_bytes)
    monkeypatch.setattr(StorageService, "upload_from_path", upload)

    previous = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())  # a fresh worker process
    try:
        assert finalize_live_audio.run(str(uuid.uuid4()), str(uuid.uuid4())).endswith("/live/audio.wav")
        loop = asyncio.get_event_loop()
        assert not loop.is_closed()
        loop.close()
    finally:
        asyncio.set_event_loop_policy(previous)
