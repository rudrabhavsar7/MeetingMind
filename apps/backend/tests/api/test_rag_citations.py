"""Ask AI citations must carry what the console shows, and skip deleted meetings."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.api.v1 import rag
from app.core.config import get_settings


class FakeSession:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.statement = ""

    async def execute(self, statement: Any) -> Any:
        self.statement = str(statement)
        return SimpleNamespace(all=lambda: self.rows)


async def test_citations_name_the_meeting_and_the_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"use_mock_ai": True})
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    chunk = SimpleNamespace(
        id=uuid.uuid4(),
        meeting_id=uuid.uuid4(),
        text="We will keep PostgreSQL.",
        start_time=62.5,
        end_time=70.0,
        embedding=[1.0] * settings.embedding_dimensions,
    )
    started = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    session = FakeSession([(chunk, "Planning call", started)])

    response = await rag.rag_chat(
        workspace_id=uuid.uuid4(),
        payload=rag.ChatRequest(question="What about the database?"),
        membership=None,  # type: ignore[arg-type]
        db=session,  # type: ignore[arg-type]
    )

    citation = response.citations[0]
    assert (citation.meeting_title, citation.meeting_date) == ("Planning call", started)
    assert (citation.start_time, citation.end_time) == (62.5, 70.0)
    assert "meetings.deleted_at IS NULL" in session.statement
    assert "transcript_chunks.workspace_id" in session.statement
