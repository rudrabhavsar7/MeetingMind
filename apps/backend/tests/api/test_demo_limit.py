"""The demo's daily meeting cap."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from app.api.demo_limit import demo_meeting_limit
from app.api.v1.meetings import router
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
