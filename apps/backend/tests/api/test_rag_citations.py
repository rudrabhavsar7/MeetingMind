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


async def test_the_answer_cites_sources_by_number_not_by_chunk_id(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"use_mock_ai": False, "llm_provider": "ollama"})
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    chunks = [
        SimpleNamespace(
            id=uuid.uuid4(),
            meeting_id=uuid.uuid4(),
            text=text,
            start_time=1.0,
            end_time=2.0,
            embedding=[1.0] * settings.embedding_dimensions,
        )
        for text in ("I move that we select design number 12.", "The motion has passed.")
    ]
    prompts: list[str] = []

    class Model:
        async def answer(self, prompt: str) -> str:
            prompts.append(prompt)
            # As seen from gpt-oss: ids in brackets, with non-breaking hyphens.
            first, second = (str(chunk.id).replace("-", "\u2011") for chunk in chunks)
            return f"Design 12 was selected (see [chunk {first}] and the vote in [chunk {second}])."

    monkeypatch.setattr(rag, "get_llm_service", lambda _: Model())
    rows = [(chunk, "Vote", datetime(2026, 1, 1, tzinfo=UTC)) for chunk in chunks]

    response = await rag.rag_chat(
        workspace_id=uuid.uuid4(),
        payload=rag.ChatRequest(question="Which design?"),
        membership=None,  # type: ignore[arg-type]
        db=FakeSession(rows),  # type: ignore[arg-type]
    )

    assert response.answer == "Design 12 was selected (see [1] and the vote in [2])."
    assert "[1] I move that we select design number 12." in prompts[0]
    assert not any(str(chunk.id) in prompts[0] for chunk in chunks)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Yes [chunk {a}, chunk {b}].", "Yes [1][2]."),
        ("Yes, chunk {a} says so.", "Yes, [1] says so."),
        ("Yes [{B}].", "Yes [2]."),
        ("Design 12 [{a}], as voted [{b}].", "Design 12 [1], as voted [2]."),
        ("Yes [00000000-0000-0000-0000-000000000000].", "Yes."),
        ("Yes \u30101\u2020source\u3011.", "Yes [1]."),
        ("Yes (chunk 00000000-0000-0000-0000-000000000000).", "Yes."),
        ("Nothing to change:  two spaces (), [1].", "Nothing to change:  two spaces (), [1]."),
    ],
)
def test_tidy_citations(answer: str, expected: str) -> None:
    a, b = "1f356158-a778-4dfa-a184-c6ead8506b20", "f51e05bd-5842-4fa5-aa6a-1c39d08c4d9f"
    assert rag.tidy_citations(answer.format(a=a, b=b, B=b.upper()), [a, b]) == expected
