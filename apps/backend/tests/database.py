"""A real Postgres for tests whose point is what ends up in the database.

Set MEETINGMIND_TEST_DATABASE_URL to a disposable database (CI provides one); without it these
tests are skipped. Every run drops and recreates all tables.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Callable, Coroutine, Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import app.db.session
from app.db.base import Base
from app.models import Meeting, User, Workspace
from app.models.enums import MeetingSourceType, MeetingStatus

URL = os.environ.get("MEETINGMIND_TEST_DATABASE_URL")


class Database:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], loop: asyncio.AbstractEventLoop) -> None:
        self.sessions = sessions
        self.loop = loop

    def run[T](self, work: Callable[[AsyncSession], Coroutine[Any, Any, T]]) -> T:
        async def _go() -> T:
            async with self.sessions() as session:
                result = await work(session)
                await session.commit()
                return result

        return self.loop.run_until_complete(_go())

    def add_meeting(self, **fields: Any) -> Meeting:
        async def _add(session: AsyncSession) -> Meeting:
            tag = uuid.uuid4().hex
            user = User(email=f"{tag}@example.com", full_name="t")
            workspace = Workspace(name="w", slug=tag)
            session.add_all([user, workspace])
            await session.flush()
            values = {"status": MeetingStatus.TRANSCRIBING, "source_type": MeetingSourceType.EXTENSION_CAPTURE} | fields
            meeting = Meeting(workspace_id=workspace.id, created_by_user_id=user.id, title="t", **values)
            session.add(meeting)
            await session.flush()
            return meeting

        return self.run(_add)


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[Database]:
    if not URL:
        pytest.skip("MEETINGMIND_TEST_DATABASE_URL is not set")
    engine = create_async_engine(URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    # Tasks import the session factory when they run, so this points them at the test database.
    monkeypatch.setattr(app.db.session, "AsyncSessionLocal", sessions)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def _reset() -> None:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.run_sync(Base.metadata.create_all)

    loop.run_until_complete(_reset())
    yield Database(sessions, loop)
    loop.run_until_complete(engine.dispose())
    loop.close()
    asyncio.set_event_loop(None)
