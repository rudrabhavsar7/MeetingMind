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


class _PromptedLLMService(ABC):
    """The prompts and parsing every real provider shares; subclasses only send the request."""

    @abstractmethod
    async def _chat(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        """``schema`` describes the JSON object wanted; without one the reply is free text."""

    async def answer(self, prompt: str) -> str:
        return await self._chat(prompt)

    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion:
        prompt = (
            "You are a meeting summarizer. Given the following transcript, provide:\n"
            "1. A concise executive summary (2-4 sentences)\n"
            "2. A list of key points (bullet points)\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: {"executive_summary": "...", "key_points": ["..."]}'
        )
        # Errors propagate: the task retries and then marks the meeting failed.
        data = json.loads(await self._chat(prompt, _SUMMARY_SCHEMA))
        summary = data.get("executive_summary") if isinstance(data, dict) else None
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("LLM response has no executive_summary")
        return SummaryVersion(
            version=1,
            executive_summary=summary.strip(),
            key_points=_strings(data.get("key_points")),
        )

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]:
        prompt = (
            "Extract action items from this meeting transcript. "
            "Each action item should have: text, assignee_name (if mentioned), due_date (if mentioned).\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: {"action_items": [{"text": "...", "assignee_name": "...", "due_date": "..."}]}'
        )
        return [
            ActionItem(
                workspace_id=uuid.uuid4(),
                meeting_id=meeting_id,
                text=item["text"],
                assignee_name=_optional_string(item.get("assignee_name"), 255),
            )
            for item in _records(json.loads(await self._chat(prompt, _ACTION_ITEMS_SCHEMA)), "action_items")
        ]

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]:
        prompt = (
            "Extract decisions from this meeting transcript. "
            "Each decision should have: title, text, rationale (if given).\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: {"decisions": [{"title": "...", "text": "...", "rationale": "..."}]}'
        )
        return [
            Decision(
                workspace_id=uuid.uuid4(),
                meeting_id=meeting_id,
                title=_optional_string(item.get("title"), 255) or "Decision",
                text=item["text"],
                rationale=_optional_string(item.get("rationale")),
            )
            for item in _records(json.loads(await self._chat(prompt, _DECISIONS_SCHEMA)), "decisions")
        ]


class OllamaLLMService(_PromptedLLMService):
    def __init__(self, model: str = "llama3.2", base_url: str = "http://localhost:11434"):
        self.model = model
        self.base_url = base_url.rstrip("/")

    async def _chat(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        import httpx

        body: dict[str, Any] = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "stream": False}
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

    def __init__(self, model: str, base_url: str, api_key: str | None = None, reasoning_effort: str | None = None):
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
                client, f"{self.base_url}/chat/completions", waits=2 if schema else 0, headers=bearer(self.api_key), json=body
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
