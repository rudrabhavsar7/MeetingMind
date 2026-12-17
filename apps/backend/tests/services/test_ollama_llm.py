from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from app.services.ai import OllamaLLMService

REAL_CLIENT = httpx.AsyncClient


def answer(monkeypatch: pytest.MonkeyPatch, content: str) -> list[dict[str, Any]]:
    """Make Ollama's chat endpoint reply with ``content``; returns the request bodies it received."""
    requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": content}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs))
    return requests


async def test_asks_ollama_for_json(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = answer(monkeypatch, '{"executive_summary": "Shipped.", "key_points": ["a", 2]}')
    summary = await OllamaLLMService().generate_summary(uuid.uuid4(), "text")
    assert requests[0]["format"]["required"] == ["executive_summary", "key_points"]
    assert (summary.executive_summary, summary.key_points) == ("Shipped.", ["a"])


@pytest.mark.parametrize("content", ["Sure! Here is the summary", "{}", '{"executive_summary": "  "}', "[]"])
async def test_unusable_summary_is_an_error_not_a_placeholder(monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    answer(monkeypatch, content)
    with pytest.raises(ValueError):
        await OllamaLLMService().generate_summary(uuid.uuid4(), "text")


async def test_items_are_read_from_the_wrapping_object(monkeypatch: pytest.MonkeyPatch) -> None:
    answer(monkeypatch, '{"action_items": [{"text": "Send notes", "assignee_name": ["x"]}, {"text": ""}, "junk"]}')
    items = await OllamaLLMService().extract_action_items(uuid.uuid4(), "text")
    assert [(item.text, item.assignee_name) for item in items] == [("Send notes", None)]

    answer(monkeypatch, '{"decisions": [{"text": "Use HNSW"}]}')
    decisions = await OllamaLLMService().extract_decisions(uuid.uuid4(), "text")
    assert [(d.title, d.text) for d in decisions] == [("Decision", "Use HNSW")]
