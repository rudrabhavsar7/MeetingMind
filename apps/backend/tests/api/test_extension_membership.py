from __future__ import annotations

import uuid
from typing import Any

from app.api.v1.extension import _find_membership
from app.models.workspace import WorkspaceMembership


async def test_membership_is_looked_up_by_user_and_workspace_not_primary_key() -> None:
    user_id, workspace_id = uuid.uuid4(), uuid.uuid4()
    found = WorkspaceMembership(user_id=user_id, workspace_id=workspace_id)
    statements: list[Any] = []

    class Result:
        def scalar_one_or_none(self) -> WorkspaceMembership:
            return found

    class Session:
        async def execute(self, statement: Any) -> Result:
            statements.append(statement)
            return Result()

    assert await _find_membership(Session(), user_id, workspace_id) is found  # type: ignore[arg-type]
    assert set(statements[0].compile().params.values()) == {user_id, workspace_id}
