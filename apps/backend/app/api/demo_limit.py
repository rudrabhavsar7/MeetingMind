"""The demo's daily caps: refuse new work up front rather than fail it when the provider quota runs out."""

import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException
from redis import asyncio as redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.models.meeting import Meeting

MEETINGS_MESSAGE = "Demo limit reached: this demo accepts at most {limit} new meetings a day. Please try again after 00:00 UTC."
QUESTIONS_MESSAGE = "Demo limit reached: this demo answers at most {limit} questions a day. Please try again after 00:00 UTC."

logger = logging.getLogger(__name__)


def _today() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _refusal(message: str) -> HTTPException:
    seconds = int((_today() + timedelta(days=1) - datetime.now(UTC)).total_seconds())
    return HTTPException(status_code=429, detail=message, headers={"Retry-After": str(seconds)})


def demo_meeting_limit(member: Callable[..., Any]) -> Callable[..., Coroutine[Any, Any, None]]:
    """Dependency for the routes that create meetings; ``member`` authenticates the caller first."""

    async def enforce(
        _: Annotated[Any, Depends(member)],
        session: Annotated[AsyncSession, Depends(get_db_session)],
        settings: Annotated[Settings, Depends(get_settings)],
    ) -> None:
        limit = settings.demo_daily_meeting_limit
        if not limit:
            return
        # Every workspace shares the provider quota, and deleting a meeting does not give it back.
        created = await session.scalar(select(func.count()).select_from(Meeting).where(Meeting.created_at >= _today()))
        if (created or 0) >= limit:
            raise _refusal(MEETINGS_MESSAGE.format(limit=limit))

    return enforce


def demo_question_limit(member: Callable[..., Any]) -> Callable[..., Coroutine[Any, Any, None]]:
    """Dependency for Ask AI. Questions are not stored, so they are counted in Redis."""

    async def enforce(
        _: Annotated[Any, Depends(member)],
        settings: Annotated[Settings, Depends(get_settings)],
    ) -> None:
        limit = settings.demo_daily_question_limit
        if not limit:
            return
        key = f"mm:demo:questions:{_today():%Y-%m-%d}"
        try:
            async with redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2) as client:
                asked = await client.incr(key)
                await client.expire(key, 172_800)
        except Exception:
            # The cap protects a free quota; losing the count must not take Ask AI down.
            logger.warning("Could not count an Ask AI question against the demo limit", exc_info=True)
            return
        if asked > limit:
            raise _refusal(QUESTIONS_MESSAGE.format(limit=limit))

    return enforce
