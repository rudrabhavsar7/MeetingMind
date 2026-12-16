"""Short-lived, single-use handshake tokens for the live-audio WebSocket.

Per 04-backend/realtime-protocol.md §4: opaque, scoped to user + workspace + meeting, valid for at
most 15 minutes, and consumed by the handshake. A reconnect mints a new token through
``POST .../stream-token``. Tokens live in Redis (hashed) so every API process can validate them
and nothing about them touches the database schema.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Protocol

from app.core.config import get_settings
from app.core.security import generate_opaque_token, hash_opaque_token

KEY_PREFIX = "stream-token:"


@dataclass(frozen=True)
class StreamTokenClaims:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    meeting_id: uuid.UUID


@dataclass(frozen=True)
class IssuedStreamToken:
    token: str
    expires_at: datetime


class TokenStore(Protocol):
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    async def pop(self, key: str) -> str | None:
        """Atomically return and delete the value (None if missing/expired)."""
        ...


class RedisTokenStore:
    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._redis: Any = None

    def _client(self) -> Any:
        if self._redis is None:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(self._redis_url, decode_responses=True)
        return self._redis

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._client().set(key, value, ex=ttl_seconds)

    async def pop(self, key: str) -> str | None:
        value = await self._client().getdel(key)
        return None if value is None else str(value)


class InMemoryTokenStore:
    """Process-local store for unit tests and single-process development."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, datetime]] = {}

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._data[key] = (value, datetime.now(UTC) + timedelta(seconds=ttl_seconds))

    async def pop(self, key: str) -> str | None:
        item = self._data.pop(key, None)
        if item is None or item[1] <= datetime.now(UTC):
            return None
        return item[0]


class StreamTokenService:
    def __init__(self, store: TokenStore, ttl_seconds: int = 900) -> None:
        self._store = store
        self._ttl = ttl_seconds

    async def issue(self, user_id: uuid.UUID, workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> IssuedStreamToken:
        token = generate_opaque_token()
        claims = {"user_id": str(user_id), "workspace_id": str(workspace_id), "meeting_id": str(meeting_id)}
        await self._store.set(KEY_PREFIX + hash_opaque_token(token), json.dumps(claims), self._ttl)
        return IssuedStreamToken(token=token, expires_at=datetime.now(UTC) + timedelta(seconds=self._ttl))

    async def consume(self, token: str, workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> StreamTokenClaims | None:
        """Validate and burn a token. Returns None for unknown, expired, reused or mis-scoped tokens."""
        raw = await self._store.pop(KEY_PREFIX + hash_opaque_token(token))
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            claims = StreamTokenClaims(
                user_id=uuid.UUID(data["user_id"]),
                workspace_id=uuid.UUID(data["workspace_id"]),
                meeting_id=uuid.UUID(data["meeting_id"]),
            )
        except (ValueError, KeyError, TypeError):
            return None
        if claims.workspace_id != workspace_id or claims.meeting_id != meeting_id:
            return None
        return claims


@lru_cache
def _redis_store() -> RedisTokenStore:
    return RedisTokenStore(get_settings().redis_url)


def get_stream_token_service() -> StreamTokenService:
    return StreamTokenService(_redis_store(), ttl_seconds=get_settings().stream_token_ttl_seconds)
