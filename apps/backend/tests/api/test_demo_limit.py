"""The demo's daily caps."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from app.api import demo_limit
from app.api.demo_limit import demo_meeting_limit, demo_question_limit
from app.api.v1.meetings import router
from app.api.v1.rag import router as rag_router
from app.core.config import Settings
from tests.database import Database


def check(db: Database, limit: int) -> None:
    enforce = demo_meeting_limit(lambda: None)
    db.run(lambda session: enforce(None, session, Settings(demo_daily_meeting_limit=limit)))


def test_a_new_meeting_is_refused_once_the_day_is_full(db: Database) -> None:
    db.add_meeting()
    check(db, 0)  # off
    check(db, 1000)
    with pytest.raises(HTTPException) as raised:
        check(db, 1)
    assert raised.value.status_code == 429
    assert str(raised.value.detail).startswith("Demo limit reached")
    assert raised.value.headers and int(raised.value.headers["Retry-After"]) > 0


def test_every_route_that_creates_a_meeting_is_capped() -> None:
    capped = {
        route.path
        for route in router.routes
        if isinstance(route, APIRoute) and any("demo_meeting_limit" in d.call.__qualname__ for d in route.dependant.dependencies)
    }
    assert capped == {"/live", "/import/presigned-url"}


class FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def __aenter__(self) -> FakeRedis:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def incr(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key: str, seconds: int) -> None:
        return None


async def test_questions_are_refused_once_the_day_is_full(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRedis()
    monkeypatch.setattr(demo_limit.redis, "from_url", lambda *_, **__: fake)
    enforce = demo_question_limit(lambda: None)
    await enforce(None, Settings(demo_daily_question_limit=0))
    assert fake.counts == {}

    await enforce(None, Settings(demo_daily_question_limit=1))
    with pytest.raises(HTTPException) as raised:
        await enforce(None, Settings(demo_daily_question_limit=1))
    assert raised.value.status_code == 429
    assert "questions a day" in str(raised.value.detail)


async def test_ask_ai_stays_up_when_the_count_cannot_be_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*_: object, **__: object) -> None:
        raise ConnectionError("no redis")

    monkeypatch.setattr(demo_limit.redis, "from_url", unreachable)
    await demo_question_limit(lambda: None)(None, Settings(demo_daily_question_limit=1))


def test_ask_ai_is_capped() -> None:
    (route,) = [route for route in rag_router.routes if isinstance(route, APIRoute)]
    assert any("demo_question_limit" in d.call.__qualname__ for d in route.dependant.dependencies)
