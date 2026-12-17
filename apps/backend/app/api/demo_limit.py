"""The demo's daily meeting cap: refuse a new meeting up front rather than fail it when the quota runs out."""

from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.models.meeting import Meeting

MESSAGE = "Demo limit reached: this demo accepts {limit} new meetings a day. Please try again after 00:00 UTC."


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
        now = datetime.now(UTC)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        # Every workspace shares the provider quota, and deleting a meeting does not give it back.
        created = await session.scalar(select(func.count()).select_from(Meeting).where(Meeting.created_at >= today))
        if (created or 0) >= limit:
            seconds = int((today + timedelta(days=1) - now).total_seconds())
            raise HTTPException(status_code=429, detail=MESSAGE.format(limit=limit), headers={"Retry-After": str(seconds)})

    return enforce
