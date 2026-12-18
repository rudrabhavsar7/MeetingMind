"""The public demo's shared viewer account, against a real database."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.v1.meetings import get_storage_service
from app.cli import seed
from app.core.config import Settings, get_settings
from app.main import create_app
from tests.database import Database

ADMIN = ("admin@demo.example.com", "admin-password-long")
VIEWER = ("viewer@demo.example.com", "viewer-password-long")


def _settings(viewer_password: str = VIEWER[1]) -> Settings:
    return Settings(
        seed_admin_email=ADMIN[0],
        seed_admin_password=ADMIN[1],
        seed_sample_meeting=False,
        demo_viewer_email=VIEWER[0],
        demo_viewer_password=viewer_password,
        demo_notice="Demo mode",
        storage_access_key="test-access",
        storage_secret_key="test-secret",
    )


def _login(client: TestClient, email: str, password: str) -> tuple[dict[str, str], str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["workspaces"][0]["id"]


@pytest.fixture
def demo(db: Database, monkeypatch: pytest.MonkeyPatch) -> Database:
    monkeypatch.setattr(seed, "AsyncSessionLocal", db.sessions)
    db.loop.run_until_complete(seed.run(_settings()))
    return db


def test_viewer_reads_and_asks_but_changes_nothing(demo: Database) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = _settings
    with TestClient(app) as client:
        headers, workspace = _login(client, *VIEWER)
        meetings = f"/api/v1/workspaces/{workspace}/meetings"

        assert client.get(meetings, headers=headers).status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).json()["data"]["workspaces"][0]["role"] == "viewer"
        assert client.post(f"/api/v1/workspaces/{workspace}/rag/chat", headers=headers, json={"question": "What now?"}).status_code == 200

        other = uuid.uuid4()
        writes = [
            ("POST", f"{meetings}/live", {"source_type": "extension_capture"}),
            (
                "POST",
                f"{meetings}/import/presigned-url",
                {"title": "t", "filename": "a.mp3", "mime_type": "audio/mpeg", "file_size_bytes": 10},
            ),
            ("DELETE", f"{meetings}/{other}", None),
            ("PATCH", f"{meetings}/{other}/action-items/{other}", {}),
            ("PATCH", f"/api/v1/workspaces/{workspace}", {"name": "mine"}),
            ("PATCH", "/api/v1/users/me", {"full_name": "x"}),
            ("POST", "/api/v1/auth/change-password", {"current_password": VIEWER[1], "new_password": "another-long-password"}),
            ("POST", "/api/v1/extension/connect", {"workspace_id": workspace, "extension_version": "1.0.0"}),
        ]
        for method, url, body in writes:
            response = client.request(method, url, headers=headers, json=body)
            assert (response.status_code, response.json()["detail"]) == (403, "This demo account is read-only."), (method, url)

        admin_headers, admin_workspace = _login(client, *ADMIN)
        assert admin_workspace == workspace
        response = client.post(f"{meetings}/import/presigned-url", headers=admin_headers, json=writes[1][2])
        assert response.status_code == 201, response.text
        # Recordings are kept in the demo workspace, so they can be played back.
        meeting = client.get(f"{meetings}/{response.json()['data']['meeting_id']}", headers=admin_headers)
        assert meeting.json()["data"]["raw_audio_retained"] is True

        assert client.get("/api/v1/health/notice").json() == {"notice": "Demo mode"}


def test_seeding_again_with_a_new_password_replaces_the_old_one(demo: Database) -> None:
    demo.loop.run_until_complete(seed.run(_settings("rotated-viewer-password")))
    app = create_app()
    app.dependency_overrides[get_settings] = _settings
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": VIEWER[0], "password": VIEWER[1]}).status_code == 401
        _login(client, VIEWER[0], "rotated-viewer-password")


class _StoredImport:
    """Object storage holding only what an import leaves behind: the uploaded file."""

    async def object_exists(self, object_key: str) -> bool:
        return False

    async def list_object_keys(self, prefix: str) -> list[str]:
        return [prefix + "call.mp3"]

    async def generate_presigned_put_url(self, object_key: str, **_: object) -> str:
        return "http://storage.invalid/" + object_key

    async def generate_presigned_get_url(self, object_key: str) -> str:
        return "http://storage.invalid/" + object_key


def test_an_imported_recording_can_be_played_back(demo: Database) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = _settings
    app.dependency_overrides[get_storage_service] = _StoredImport
    with TestClient(app) as client:
        admin, workspace = _login(client, *ADMIN)
        meetings = f"/api/v1/workspaces/{workspace}/meetings"
        upload = {"title": "t", "filename": "call.mp3", "mime_type": "audio/mpeg", "file_size_bytes": 10}
        meeting = client.post(f"{meetings}/import/presigned-url", headers=admin, json=upload).json()["data"]["meeting_id"]

        viewer, _ = _login(client, *VIEWER)
        response = client.get(f"{meetings}/{meeting}/media-url", headers=viewer)
        assert response.status_code == 200, response.text
        assert response.json()["media_url"].endswith(f"meetings/{meeting}/imports/call.mp3")
