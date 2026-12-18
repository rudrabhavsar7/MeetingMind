"""What each workspace role may change (02-engineering/authorization.md), against a real database."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.security import create_access_token
from app.main import create_app
from app.models import User, Workspace, WorkspaceMembership
from app.models.enums import WorkspaceRole
from tests.database import Database

# A viewer may ask questions and rate answers; everything else that is not a read is refused.
OPEN_TO_VIEWERS = ("/rag/chat", "/ai-feedback")


def _workspace_with(db: Database, *roles: WorkspaceRole) -> tuple[uuid.UUID, dict[WorkspaceRole, dict[str, str]]]:
    async def _add(session):  # type: ignore[no-untyped-def]
        workspace = Workspace(name="w", slug=uuid.uuid4().hex)
        session.add(workspace)
        await session.flush()
        users = {}
        for role in roles:
            user = User(email=f"{uuid.uuid4().hex}@example.com", full_name=role.value)
            session.add(user)
            await session.flush()
            session.add(WorkspaceMembership(user_id=user.id, workspace_id=workspace.id, role=role))
            users[role] = user.id
        return workspace.id, users

    workspace_id, users = db.run(_add)
    settings = get_settings()
    headers = {}
    for role, user_id in users.items():
        token = create_access_token(
            subject=user_id,
            secret=settings.jwt_secret.get_secret_value(),
            algorithm=settings.jwt_algorithm,
            expires_delta=timedelta(minutes=5),
        )
        headers[role] = {"Authorization": f"Bearer {token}"}
    return workspace_id, headers


def _write_routes(client: TestClient, workspace_id: uuid.UUID) -> list[tuple[str, str]]:
    routes = []
    for path, operations in client.app.openapi()["paths"].items():  # type: ignore[attr-defined]
        if "{workspace_id}" not in path or path.endswith(OPEN_TO_VIEWERS):
            continue
        url = path.replace("{workspace_id}", str(workspace_id))
        while "{" in url:
            url = url[: url.index("{")] + str(uuid.uuid4()) + url[url.index("}") + 1 :]
        routes += [(method.upper(), url) for method in operations if method in ("post", "put", "patch", "delete")]
    return routes


def test_a_viewer_is_refused_every_change_in_a_workspace(db: Database) -> None:
    workspace_id, headers = _workspace_with(db, WorkspaceRole.VIEWER)
    with TestClient(create_app()) as client:
        routes = _write_routes(client, workspace_id)
        assert len(routes) > 10
        for method, url in routes:
            response = client.request(method, url, headers=headers[WorkspaceRole.VIEWER], json={})
            assert response.status_code == 403, (method, url, response.status_code, response.text)

        connect = {"workspace_id": str(workspace_id), "extension_version": "1.0.0", "browser": "chrome", "permissions_granted": []}
        assert client.post("/api/v1/extension/connect", headers=headers[WorkspaceRole.VIEWER], json=connect).status_code == 403
        assert client.get(f"/api/v1/workspaces/{workspace_id}/meetings", headers=headers[WorkspaceRole.VIEWER]).status_code == 200


def test_only_owners_and_admins_delete_meetings(db: Database) -> None:
    workspace_id, headers = _workspace_with(db, WorkspaceRole.MEMBER, WorkspaceRole.ADMIN, WorkspaceRole.OWNER)
    url = f"/api/v1/workspaces/{workspace_id}/meetings/{uuid.uuid4()}"
    with TestClient(create_app()) as client:
        assert client.delete(url, headers=headers[WorkspaceRole.MEMBER]).status_code == 403
        for role in (WorkspaceRole.ADMIN, WorkspaceRole.OWNER):
            assert client.delete(url, headers=headers[role]).status_code == 404  # allowed; there is no such meeting
