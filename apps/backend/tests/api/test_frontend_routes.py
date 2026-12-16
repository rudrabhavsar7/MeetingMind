"""Pins the meeting-page routes the web console calls.

The frontend side of the same contract is apps/frontend/__tests__/meeting-detail.test.tsx.
"""

import pytest

from app.main import create_app

MEETING = "/api/v1/workspaces/{workspace_id}/meetings/{meeting_id}"


def test_ask_ai_route_exists() -> None:
    assert "post" in create_app().openapi()["paths"]["/api/v1/workspaces/{workspace_id}/rag/chat"]


@pytest.mark.parametrize(("method", "path"), [("GET", "/media-url")])
def test_recording_route_exists(method: str, path: str) -> None:
    assert method.lower() in create_app().openapi()["paths"].get(MEETING + path, {})


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ""),
        ("GET", "/transcript"),
        ("PATCH", "/transcript/speakers/{speaker_label}"),
        ("GET", "/action-items"),
        ("PATCH", "/action-items/{item_id}"),
        ("GET", "/decisions"),
        ("GET", "/summaries"),
        ("POST", "/summaries/regenerate"),
    ],
)
def test_meeting_page_route_exists(method: str, path: str) -> None:
    operations = create_app().openapi()["paths"].get(MEETING + path, {})

    assert method.lower() in operations
