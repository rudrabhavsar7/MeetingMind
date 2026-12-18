import uuid
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.v1.workspaces import list_workspace_action_items


def test_workspace_action_items_requires_auth(client: TestClient) -> None:
    response = client.get("/api/v1/workspaces/00000000-0000-0000-0000-000000000001/action-items")
    assert response.status_code == 401


def test_workspace_action_items_in_openapi(client: TestClient) -> None:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/workspaces/{workspace_id}/action-items" in paths
    assert "get" in paths["/api/v1/workspaces/{workspace_id}/action-items"]


async def test_action_items_of_a_deleted_meeting_are_not_listed() -> None:
    statements: list[str] = []

    class Session:
        async def execute(self, statement: object) -> SimpleNamespace:
            statements.append(str(statement))
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    await list_workspace_action_items(uuid.uuid4(), membership=None, db=Session())  # type: ignore[arg-type]

    assert "meetings.deleted_at IS NULL" in statements[0]
