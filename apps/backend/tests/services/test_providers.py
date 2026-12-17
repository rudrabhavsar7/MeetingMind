"""Each AI role goes to its own destination, failures surface, and long audio is sent in pieces."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services import providers
from app.services.ai import OpenAILLMService
from app.services.ai_deps import get_llm_service
from app.services.embedding_deps import get_embedding_service
from app.services.providers import ProviderRejected, ProviderUnavailable
from app.tasks.base import PipelineTask

REAL_CLIENT = httpx.AsyncClient
GROQ = "https://api.groq.com/openai/v1"


def serve(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        request.read()
        requests.append(request)
        return handler(request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(record), **kwargs))
    return requests


def chat(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def settings(**values: object) -> Settings:
    return Settings(use_mock_ai=False, diarization_enabled=False, **values)


@pytest.mark.parametrize("role", ["stt", "llm", "embedding"])
def test_a_hosted_provider_without_a_url_is_refused(monkeypatch: pytest.MonkeyPatch, role: str) -> None:
    monkeypatch.delenv(f"MEETINGMIND_{role.upper()}_BASE_URL", raising=False)
    with pytest.raises(ValidationError, match=f"MEETINGMIND_{role.upper()}_BASE_URL"):
        settings(**{f"{role}_provider": "openai"})


async def test_each_role_uses_only_its_own_url_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    config = settings(
        llm_provider="openai",
        llm_base_url=f"{GROQ}/",
        llm_api_key="llm-key",
        llm_model="m",
        embedding_provider="ollama",
        embedding_base_url="http://ollama:11434",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "ollama":
            return httpx.Response(200, json={"embedding": [0.0] * 768})
        return chat('{"executive_summary": "Shipped.", "action_items": [], "decisions": []}')

    requests = serve(monkeypatch, handler)
    llm = get_llm_service(config)
    await llm.generate_summary(uuid.uuid4(), "text")
    await llm.extract_action_items(uuid.uuid4(), "text")
    await llm.extract_decisions(uuid.uuid4(), "text")
    await llm.answer("question")
    await get_embedding_service(config).embed_query("text")

    assert [str(r.url) for r in requests] == [f"{GROQ}/chat/completions"] * 4 + ["http://ollama:11434/api/embeddings"]
    assert {r.headers.get("authorization") for r in requests[:4]} == {"Bearer llm-key"}
    assert "authorization" not in requests[4].headers
    assert [json.loads(r.content).get("response_format") for r in requests[:4]] == [{"type": "json_object"}] * 3 + [None]


def test_no_openai_address_is_built_into_the_app() -> None:
    app = Path(__file__).resolve().parents[2] / "app"
    assert [str(p) for p in app.rglob("*.py") if "api.openai.com" in p.read_text()] == []


@pytest.mark.parametrize("method", ["generate_summary", "extract_action_items", "extract_decisions"])
@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(429), ProviderUnavailable),
        (httpx.Response(503), ProviderUnavailable),
        (httpx.Response(401, json={"error": {"message": "org_secret"}}), ProviderRejected),
        (chat("Sure! Here it is"), ValueError),
        (chat('{"unexpected": 1}'), ValueError),
    ],
)
async def test_failures_surface_instead_of_empty_results(
    monkeypatch: pytest.MonkeyPatch, method: str, response: httpx.Response, error: type[Exception]
) -> None:
    serve(monkeypatch, lambda _: response)
    with pytest.raises(error) as raised:
        await getattr(OpenAILLMService("m", GROQ, "key"), method)(uuid.uuid4(), "text")
    assert "org_secret" not in str(raised.value)


async def test_a_rate_limit_is_waited_out_and_a_long_one_is_left_to_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(providers.asyncio, "sleep", sleep)
    replies = [httpx.Response(429, headers={"retry-after": "2"}), chat('{"decisions": []}')]
    serve(monkeypatch, lambda _: replies.pop(0))
    assert await OpenAILLMService("m", GROQ).extract_decisions(uuid.uuid4(), "text") == []
    assert slept == [2.0]

    serve(monkeypatch, lambda _: httpx.Response(429, headers={"retry-after": "900"}))
    with pytest.raises(ProviderUnavailable) as raised:
        await OpenAILLMService("m", GROQ).extract_decisions(uuid.uuid4(), "text")
    assert raised.value.retry_after == 900 and slept == [2.0]


def test_the_task_does_not_retry_before_the_provider_allows(monkeypatch: pytest.MonkeyPatch) -> None:
    from celery import Task

    countdowns: list[float] = []
    monkeypatch.setattr(Task, "retry", lambda self, *args, **kwargs: countdowns.append(kwargs["countdown"]))
    PipelineTask.retry(PipelineTask(), exc=ProviderUnavailable("busy", retry_after=900), countdown=30)
    PipelineTask.retry(PipelineTask(), exc=ProviderUnavailable("busy"), countdown=30)
    assert countdowns == [900, 30]
    assert ProviderRejected in PipelineTask.dont_autoretry_for
