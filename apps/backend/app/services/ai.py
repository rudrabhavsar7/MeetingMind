from __future__ import annotations

import json
import uuid
from abc import ABC, abstractmethod
from typing import Any, Protocol

from app.models.ai import SummaryVersion
from app.models.meeting import ActionItem, Decision
from app.services.providers import bearer, post


class LLMService(Protocol):
    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion: ...

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]: ...

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]: ...

    async def answer(self, prompt: str) -> str: ...


def _records(data: Any, key: str) -> list[dict[str, Any]]:
    """The model's list of items (``{key: [...]}`` or a bare list), keeping only those with text.

    ``{}`` means nothing was found. Any other shape is an error, not an empty list.
    """
    if data == {}:
        return []
    if isinstance(data, dict):
        data = data.get(key)
    if not isinstance(data, list):
        raise ValueError(f"LLM response has no {key} list")
    return [item for item in data if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()]


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _optional_string(value: Any, limit: int | None = None) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


def _object(**properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties)}


_TEXT = {"type": "string"}
_SUMMARY_SCHEMA = _object(executive_summary=_TEXT, key_points={"type": "array", "items": _TEXT})
_ACTION_ITEMS_SCHEMA = _object(action_items={"type": "array", "items": _object(text=_TEXT, assignee_name=_TEXT, due_date=_TEXT)})
_DECISIONS_SCHEMA = _object(decisions={"type": "array", "items": _object(title=_TEXT, text=_TEXT, rationale=_TEXT)})


def split_transcript(text: str, limit: int) -> list[str]:
    """``text`` in parts of at most ``limit`` characters, cut between lines wherever a line allows."""
    parts: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            cut = line.rfind(" ", 0, limit + 1)
            cut = cut if cut > 0 else limit
            head, line = line[:cut], line[cut:].lstrip()
            if current:
                parts.append(current)
                current = ""
            parts.append(head)
        if current and len(current) + 1 + len(line) > limit:
            parts.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts or [""]


class _PromptedLLMService(ABC):
    """The prompts and parsing every real provider shares; subclasses only send the request.

    A transcript longer than ``max_input_chars`` is processed in parts: action items and decisions are
    collected from each, and the parts' summaries are summarised again.
    """

    max_input_chars = 8000

    @abstractmethod
    async def _chat(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        """``schema`` describes the JSON object wanted; without one the reply is free text."""

    async def answer(self, prompt: str) -> str:
        return await self._chat(prompt)

    async def _summarize(self, source: str, text: str) -> tuple[str, list[str]]:
        prompt = (
            f"You are a meeting summarizer. Given the following {source}, provide:\n"
            "1. A concise executive summary (2-4 sentences)\n"
            "2. A list of key points (bullet points)\n\n"
            f"{source.capitalize()}:\n{text}\n\n"
            'Respond in JSON format: {"executive_summary": "...", "key_points": ["..."]}'
        )
        # Errors propagate: the task retries and then marks the meeting failed.
        data = json.loads(await self._chat(prompt, _SUMMARY_SCHEMA))
        summary = data.get("executive_summary") if isinstance(data, dict) else None
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("LLM response has no executive_summary")
        return summary.strip(), _strings(data.get("key_points"))

    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion:
        source, text = "transcript", transcript_text
        while len(text) > self.max_input_chars:
            partials = []
            for part in split_transcript(text, self.max_input_chars):
                summary, points = await self._summarize(source, part)
                partials.append("\n".join([summary, *(f"- {point}" for point in points)]))
            source = "summaries of consecutive parts of one meeting"
            combined = "\n\n".join(partials)
            # A model that will not shorten its input must not loop for ever.
            text = combined if len(combined) < len(text) else combined[: self.max_input_chars]
        summary, key_points = await self._summarize(source, text)
        return SummaryVersion(version=1, executive_summary=summary, key_points=key_points)

    async def _extract(self, instruction: str, shape: str, key: str, schema: dict[str, Any], text: str) -> list[dict[str, Any]]:
        """The items found in every part of the transcript, each text once."""
        found: dict[str, dict[str, Any]] = {}
        for part in split_transcript(text, self.max_input_chars):
            prompt = f"{instruction}\n\nTranscript:\n{part}\n\nRespond in JSON format: {shape}"
            for item in _records(json.loads(await self._chat(prompt, schema)), key):
                found.setdefault(" ".join(item["text"].lower().split()), item)
        return list(found.values())

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]:
        items = await self._extract(
            "Extract action items from this meeting transcript. "
            "Each action item should have: text, assignee_name (if mentioned), due_date (if mentioned).",
            '{"action_items": [{"text": "...", "assignee_name": "...", "due_date": "..."}]}',
            "action_items",
            _ACTION_ITEMS_SCHEMA,
            transcript_text,
        )
        return [
            ActionItem(
                workspace_id=uuid.uuid4(),
                meeting_id=meeting_id,
                text=item["text"],
                assignee_name=_optional_string(item.get("assignee_name"), 255),
            )
            for item in items
        ]

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]:
        items = await self._extract(
            "Extract decisions from this meeting transcript. Each decision should have: title, text, rationale (if given).",
            '{"decisions": [{"title": "...", "text": "...", "rationale": "..."}]}',
            "decisions",
            _DECISIONS_SCHEMA,
            transcript_text,
        )
        return [
            Decision(
                workspace_id=uuid.uuid4(),
                meeting_id=meeting_id,
                title=_optional_string(item.get("title"), 255) or "Decision",
                text=item["text"],
                rationale=_optional_string(item.get("rationale")),
            )
            for item in items
        ]


class OllamaLLMService(_PromptedLLMService):
    # Ollama's default context is 2048 tokens. 8000 characters of English is about 1800, leaving too little for the reply.
    CONTEXT_TOKENS = 8192

    def __init__(self, model: str = "llama3.2", base_url: str = "http://localhost:11434", max_input_chars: int = 8000):
        self.max_input_chars = max_input_chars
        self.model = model
        self.base_url = base_url.rstrip("/")

    async def _chat(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        import httpx

        body: dict[str, Any] = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "stream": False}
        body["options"] = {"num_ctx": self.CONTEXT_TOKENS}
        if schema:
            # Constrains the output: asked only for "json", small models often return another shape.
            body["format"] = schema
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=body)
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            return str(data["message"]["content"])


class OpenAILLMService(_PromptedLLMService):
    """Any OpenAI-compatible chat completions API."""

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None = None,
        reasoning_effort: str | None = None,
        max_input_chars: int = 16000,
    ):
        self.max_input_chars = max_input_chars
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.reasoning_effort = reasoning_effort

    async def _chat(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        import httpx

        body: dict[str, Any] = {"model": self.model, "messages": [{"role": "user", "content": prompt}]}
        if schema:
            # JSON mode, not a schema: not every compatible API accepts one.
            body["response_format"] = {"type": "json_object"}
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        async with httpx.AsyncClient(timeout=120) as client:
            # Someone is waiting for an answer to a question, so only background calls sit out rate limits.
            resp = await post(
                client, f"{self.base_url}/chat/completions", waits=5 if schema else 0, headers=bearer(self.api_key), json=body
            )
            data: dict[str, Any] = resp.json()
            return str(data["choices"][0]["message"]["content"])


class MockLLMService:
    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion:
        return SummaryVersion(version=1, executive_summary="Mock summary")

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]:
        return []

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]:
        return []

    async def answer(self, prompt: str) -> str:
        return "Mock answer"
