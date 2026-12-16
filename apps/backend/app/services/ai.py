from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Protocol

from app.models.ai import SummaryVersion
from app.models.meeting import ActionItem, Decision

logger = logging.getLogger(__name__)


class LLMService(Protocol):
    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion: ...

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]: ...

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]: ...


def _records(data: Any, key: str) -> list[dict[str, Any]]:
    """The model's list of items (``{key: [...]}`` or a bare list), keeping only those with text."""
    if isinstance(data, dict):
        data = data.get(key)
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()]


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _optional_string(value: Any, limit: int | None = None) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


class OllamaLLMService:
    def __init__(self, model: str = "llama3.2", base_url: str = "http://localhost:11434"):
        self.model = model
        self.base_url = base_url

    async def _chat(self, prompt: str) -> str:
        import httpx

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                    # Without this small models wrap the JSON in prose or code fences and parsing fails.
                    "format": "json",
                },
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            return str(data["message"]["content"])

    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion:
        prompt = (
            "You are a meeting summarizer. Given the following transcript, provide:\n"
            "1. A concise executive summary (2-4 sentences)\n"
            "2. A list of key points (bullet points)\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: {"executive_summary": "...", "key_points": ["..."]}'
        )
        # Errors propagate: the task retries and then marks the meeting failed.
        data = json.loads(await self._chat(prompt))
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
        try:
            raw = await self._chat(prompt)
            items = []
            for item in _records(json.loads(raw), "action_items"):
                items.append(
                    ActionItem(
                        workspace_id=uuid.uuid4(),
                        meeting_id=meeting_id,
                        text=item["text"],
                        assignee_name=_optional_string(item.get("assignee_name"), 255),
                    )
                )
            return items
        except Exception as e:
            logger.warning("LLM action item extraction failed: %s", e)
            return []

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]:
        prompt = (
            "Extract decisions from this meeting transcript. "
            "Each decision should have: title, text, rationale (if given).\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: {"decisions": [{"title": "...", "text": "...", "rationale": "..."}]}'
        )
        try:
            raw = await self._chat(prompt)
            decisions = []
            for item in _records(json.loads(raw), "decisions"):
                decisions.append(
                    Decision(
                        workspace_id=uuid.uuid4(),
                        meeting_id=meeting_id,
                        title=_optional_string(item.get("title"), 255) or "Decision",
                        text=item["text"],
                        rationale=_optional_string(item.get("rationale")),
                    )
                )
            return decisions
        except Exception as e:
            logger.warning("LLM decision extraction failed: %s", e)
            return []


class OpenAILLMService:
    def __init__(self, model: str = "gpt-4o-mini", api_key: str | None = None, base_url: str = "https://api.openai.com/v1"):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url

    async def _chat(self, prompt: str) -> str:
        import httpx

        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json={
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            data2: dict[str, Any] = resp.json()
            return str(data2["choices"][0]["message"]["content"])

    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion:
        prompt = (
            "You are a meeting summarizer. Given the following transcript, provide:\n"
            "1. A concise executive summary (2-4 sentences)\n"
            "2. A list of key points (bullet points)\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: {"executive_summary": "...", "key_points": ["..."]}'
        )
        try:
            raw = await self._chat(prompt)
            data = json.loads(raw)
            return SummaryVersion(
                version=1,
                executive_summary=data.get("executive_summary", raw[:500]),
                key_points=data.get("key_points", []),
            )
        except Exception as e:
            logger.warning("OpenAI summary failed: %s", e)
            return SummaryVersion(version=1, executive_summary="Summary generation failed.", key_points=[])

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]:
        prompt = (
            "Extract action items from this meeting transcript. "
            "Each action item should have: text, assignee_name (if mentioned).\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: [{"text": "...", "assignee_name": "..."}]'
        )
        try:
            raw = await self._chat(prompt)
            data = json.loads(raw)
            return [
                ActionItem(workspace_id=uuid.uuid4(), meeting_id=meeting_id, text=i.get("text", ""), assignee_name=i.get("assignee_name"))
                for i in data
            ]
        except Exception as e:
            logger.warning("OpenAI action item extraction failed: %s", e)
            return []

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]:
        prompt = (
            "Extract decisions from this meeting transcript. "
            "Each decision should have: title, text, rationale.\n\n"
            f"Transcript:\n{transcript_text[:8000]}\n\n"
            'Respond in JSON format: [{"title": "...", "text": "...", "rationale": "..."}]'
        )
        try:
            raw = await self._chat(prompt)
            data = json.loads(raw)
            return [
                Decision(
                    workspace_id=uuid.uuid4(),
                    meeting_id=meeting_id,
                    title=i.get("title", "Decision"),
                    text=i.get("text", ""),
                    rationale=i.get("rationale"),
                )
                for i in data
            ]
        except Exception as e:
            logger.warning("OpenAI decision extraction failed: %s", e)
            return []


class MockLLMService:
    async def generate_summary(self, meeting_id: uuid.UUID, transcript_text: str) -> SummaryVersion:
        return SummaryVersion(version=1, executive_summary="Mock summary")

    async def extract_action_items(self, meeting_id: uuid.UUID, transcript_text: str) -> list[ActionItem]:
        return []

    async def extract_decisions(self, meeting_id: uuid.UUID, transcript_text: str) -> list[Decision]:
        return []
