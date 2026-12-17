"""Dependency readiness probes behind GET /api/v1/health/ready.

``/health`` only says the process is up; readiness says the API can actually serve a request, which is
what a container orchestrator (and ``docker compose --wait``) needs. Errors are reduced to ok/error so
the endpoint never leaks hostnames or credentials.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import text

from app.core.config import Settings
from app.db.session import AsyncSessionLocal
from app.services.storage import StorageService

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_SECONDS = 3.0


async def _database() -> bool:
    async with AsyncSessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return True


async def _redis(settings: Settings) -> bool:
    import redis.asyncio as aioredis

    client = aioredis.from_url(settings.redis_url)
    try:
        return bool(await client.ping())
    finally:
        await client.aclose()


async def _storage(settings: Settings) -> bool:
    return await StorageService(settings).bucket_reachable()


async def _run(name: str, probe: Callable[[], Awaitable[bool]]) -> tuple[str, str]:
    try:
        ok = await asyncio.wait_for(probe(), timeout=PROBE_TIMEOUT_SECONDS)
    except Exception as exc:
        logger.warning("Readiness probe %s failed: %s", name, type(exc).__name__)
        return name, "error"
    return name, "ok" if ok else "error"


async def check_readiness(settings: Settings) -> dict[str, str]:
    results = await asyncio.gather(
        _run("database", _database),
        _run("redis", lambda: _redis(settings)),
        _run("storage", lambda: _storage(settings)),
    )
    return dict(results)
