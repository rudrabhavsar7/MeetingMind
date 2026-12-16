from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.services.meeting_actions import SqlAlchemyMeetingActionRepository


@pytest.mark.parametrize("method", ["list_action_items", "list_decisions", "list_summary_versions"])
async def test_lists_load_citations_eagerly(method: str) -> None:
    """The routes read .citations outside the query; a lazy load fails on an async session."""
    statements: list[Any] = []

    class Result:
        def scalars(self) -> Result:
            return self

        def all(self) -> list[Any]:
            return []

    class Session:
        async def execute(self, statement: Any) -> Result:
            statements.append(statement)
            return Result()

    await getattr(SqlAlchemyMeetingActionRepository(Session()), method)(uuid.uuid4())  # type: ignore[arg-type]
    assert statements[0]._with_options
