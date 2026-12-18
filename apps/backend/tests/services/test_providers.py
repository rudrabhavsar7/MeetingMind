"""Each AI role goes to its own destination, failures surface, and long audio is sent in pieces."""

from __future__ import annotations

import io
import json
import uuid
import wave
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.api.v1.rag import _llm_answer
from app.core.config import Settings
from app.services import providers
from app.services.ai import OpenAILLMService, split_transcript
from app.services.ai_deps import get_llm_service
from app.services.embedding_deps import get_embedding_service
from app.services.providers import ProviderRejected, ProviderUnavailable
from app.services.transcription import HostedSTTService, build_stt_and_diarization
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


def test_the_stt_provider_setting_selects_the_hosted_service() -> None:
    stt, _ = build_stt_and_diarization(settings(stt_provider="openai", stt_base_url=GROQ))
    assert isinstance(stt, HostedSTTService)


def write_wav(path: Path, seconds: float, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\x00\x00" * int(seconds * rate))


async def test_long_audio_is_split_and_timestamps_are_merged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 25 s in 10 s pieces with 2 s overlap: pieces start at 0, 8 and 18 s of the recording.
    replies = [
        [(1, 3, "one"), (8, 12, "we ship the app on")],
        [(0, 4, "we ship the app on"), (5, 7, "friday"), (10, 14, "then we rest")],
        [(0, 4, "then we rest"), (5, 7, "bye")],
    ]
    lengths: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content
        with wave.open(io.BytesIO(body[body.index(b"RIFF") :]), "rb") as piece:
            lengths.append(piece.getnframes() / piece.getframerate())
        segments = [{"start": a, "end": b, "text": f" {text} "} for a, b, text in replies[len(lengths) - 1]]
        segments.append({"start": 0, "end": 1, "text": "Thank you.", "no_speech_prob": 0.9, "avg_logprob": -1.5})
        return httpx.Response(200, json={"segments": segments})

    requests = serve(monkeypatch, handler)
    path = tmp_path / "meeting.wav"
    write_wav(path, 25, rate=8000)  # converted to 16 kHz before it is sent
    stt = HostedSTTService("whisper", GROQ, "stt-key", "en", chunk_seconds=10, overlap_seconds=2)
    segments = await stt.transcribe_batch(uuid.uuid4(), str(path))

    assert lengths == [12, 14, 7]
    assert " ".join(s.text for s in segments) == "one we ship the app on friday then we rest bye"
    assert [s.sequence_number for s in segments] == list(range(len(segments)))
    assert (segments[0].start_time, segments[-1].end_time) == (1, 25)
    assert all(a.end_time <= b.start_time for a, b in zip(segments, segments[1:], strict=False))
    assert str(requests[0].url) == f"{GROQ}/audio/transcriptions"
    assert requests[0].headers["authorization"] == "Bearer stt-key"
    assert b"verbose_json" in requests[0].content


async def test_undecodable_audio_is_not_retried(tmp_path: Path) -> None:
    path = tmp_path / "broken.mp3"
    path.write_bytes(b"not audio")
    with pytest.raises(ProviderRejected):
        await HostedSTTService("whisper", GROQ).transcribe_batch(uuid.uuid4(), str(path))


def test_a_long_transcript_is_split_between_lines_without_losing_any_of_it() -> None:
    text = "\n".join(f"[SPEAKER_00] line {n} " + "word " * 30 for n in range(40)) + "\n" + "x" * 2500
    parts = split_transcript(text, 1000)
    assert max(len(part) for part in parts) <= 1000
    assert "".join(parts).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")
    assert split_transcript("short", 1000) == ["short"]


async def test_a_long_meeting_is_processed_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][0]["content"]
        if "meeting summarizer" in prompt:
            return chat('{"executive_summary": "' + ("Whole." if "summaries of consecutive parts" in prompt else "Part.") + '"}')
        ending = "late" if "LAST LINE" in prompt else "early"
        return chat(json.dumps({"action_items": [{"text": "Send notes"}, {"text": f"{ending} task"}]}))

    requests = serve(monkeypatch, handler)
    llm = OpenAILLMService("m", GROQ, max_input_chars=1000)
    text = "\n".join(["filler " * 20] * 20 + ["LAST LINE"])

    summary = await llm.generate_summary(uuid.uuid4(), text)
    assert summary.executive_summary == "Whole."
    prompts = [json.loads(r.content)["messages"][0]["content"] for r in requests]
    assert len(prompts) > 2 and any("LAST LINE" in p for p in prompts)

    items = await llm.extract_action_items(uuid.uuid4(), text)
    assert [item.text for item in items] == ["Send notes", "early task", "late task"]


async def test_ask_ai_can_use_its_own_model(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = serve(monkeypatch, lambda _: chat("An answer"))
    config = settings(llm_provider="openai", llm_base_url=GROQ, llm_model="summaries", llm_chat_model="questions")
    assert await _llm_answer(config, "q", "context") == "An answer"
    await get_llm_service(config).answer("q")
    assert [json.loads(r.content)["model"] for r in requests] == ["questions", "summaries"]
