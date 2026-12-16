"""Pins the meeting-page routes the web console calls.

The frontend side of the same contract is apps/frontend/__tests__/meeting-detail.test.tsx.
"""

import pytest

from app.main import create_app

MEETING = "/api/v1/workspaces/{workspace_id}/meetings/{meeting_id}"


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
