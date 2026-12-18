from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.demo_limit import demo_question_limit
from app.api.dependencies import require_workspace_member
from app.db.session import get_db_session
from app.models.meeting import Meeting, TranscriptChunk
from app.models.workspace import WorkspaceMembership
from app.services.ai_deps import get_llm_service

router = APIRouter()
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    meeting_ids: list[uuid.UUID] | None = None
    limit: int = Field(default=5, ge=1, le=20)


class CitationResponse(BaseModel):
    meeting_id: str
    meeting_title: str
    meeting_date: datetime
    chunk_id: str
    text: str
    score: float
    start_time: float
    end_time: float


class ChatResponse(BaseModel):
    answer: str
    citations: list[CitationResponse]


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(demo_question_limit(require_workspace_member))])
async def rag_chat(
    workspace_id: uuid.UUID,
    payload: ChatRequest,
    membership: Annotated[WorkspaceMembership, Depends(require_workspace_member)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ChatResponse:
    from app.core.config import get_settings
    from app.services.embedding_deps import get_embedding_service

    settings = get_settings()
    emb_service = get_embedding_service(settings)

    query_embedding = await emb_service.embed_query(payload.question)

    stmt = (
        select(TranscriptChunk, Meeting.title, Meeting.started_at)
        .join(Meeting, Meeting.id == TranscriptChunk.meeting_id)
        .where(TranscriptChunk.workspace_id == workspace_id, Meeting.deleted_at.is_(None))
    )
    if payload.meeting_ids:
        stmt = stmt.where(TranscriptChunk.meeting_id.in_(payload.meeting_ids))
    stmt = stmt.limit(200)

    result = await db.execute(stmt)
    scored: list[tuple[TranscriptChunk, str, datetime, float]] = []
    for chunk, title, started_at in result.all():
        if chunk.embedding is not None:
            score = _cosine_similarity(query_embedding, chunk.embedding)
            scored.append((chunk, title, started_at, score))

    scored.sort(key=lambda x: x[3], reverse=True)
    top_chunks = scored[: payload.limit]

    context_parts = []
    citations = []
    for number, (chunk, title, started_at, score) in enumerate(top_chunks, start=1):
        # The number is what the console shows beside each source, so the answer can point to it.
        context_parts.append(f"[{number}] {chunk.text}")
        citations.append(
            CitationResponse(
                meeting_id=str(chunk.meeting_id),
                meeting_title=title,
                meeting_date=started_at,
                start_time=chunk.start_time,
                end_time=chunk.end_time,
                chunk_id=str(chunk.id),
                text=chunk.text[:200],
                score=round(score, 4),
            )
        )

    context = "\n\n".join(context_parts) if context_parts else "No relevant context found."

    if settings.use_mock_ai or settings.llm_provider == "mock":
        answer = f"Based on the meeting transcripts, here is what I found regarding '{payload.question}':\n\n{context[:500]}"
    else:
        answer = await _llm_answer(settings, payload.question, context)
    answer = tidy_citations(answer, [citation.chunk_id for citation in citations])

    return ChatResponse(answer=answer, citations=citations)


# Models write identifiers back with typographic hyphens (U+2010 to U+2015, U+2212) as often as with ASCII ones.
_HYPHEN = r"[-\u2010-\u2015\u2212]"
_UUID = rf"[0-9a-fA-F]{{8}}(?:{_HYPHEN}[0-9a-fA-F]{{4}}){{3}}{_HYPHEN}[0-9a-fA-F]{{12}}"
_REFERENCE = rf"(?:chunks?(?:\s+id)?[\s:#]*)?{_UUID}"
_BRACKETED = re.compile(rf"[\[\u3010]\s*{_REFERENCE}(?:\s*[,;]\s*{_REFERENCE})*\s*[\]\u3011]", re.IGNORECASE)
_BARE = re.compile(_REFERENCE, re.IGNORECASE)
_LENTICULAR = re.compile(r"\u3010\s*(\d{1,2})[^\u3011]*\u3011")  # gpt-oss's own citation style


def tidy_citations(answer: str, chunk_ids: list[str]) -> str:
    """Replace internal chunk ids in an answer with the numbers of the sources shown under it."""
    numbers = {chunk_id.lower(): number for number, chunk_id in enumerate(chunk_ids, start=1)}

    def marker(match: re.Match[str]) -> str:
        found = (re.sub(_HYPHEN, "-", value).lower() for value in re.findall(_UUID, match.group()))
        return "".join(f"[{numbers[value]}]" for value in found if value in numbers)

    answer = _LENTICULAR.sub(r"[\1]", answer)
    answer, bracketed = _BRACKETED.subn(marker, answer)
    answer, bare = _BARE.subn(marker, answer)
    if bracketed or bare:
        answer = re.sub(r"\(\s*\)", "", answer)  # "()" left by an id that matches no source
        answer = re.sub(r"(?<=\S)[ \t]{2,}", " ", answer)
        answer = re.sub(r"[ \t]+(?=[.,;:])", "", answer)
    return answer


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    import math

    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _llm_answer(settings: Any, question: str, context: str) -> str:
    prompt = (
        f"You are a helpful meeting assistant. Answer the question based on the following meeting transcript context.\n\n"
        f"Context:\n{context}\n\n"
        f"Question: {question}\n\n"
        f"Answer concisely and accurately. Cite the excerpts you used by their number in square brackets, such as [1]. "
        f"Do not write any other identifier."
    )
    if settings.llm_provider == "openai" and settings.llm_chat_model:
        settings = settings.model_copy(update={"llm_model": settings.llm_chat_model})
    try:
        return await get_llm_service(settings).answer(prompt)
    except Exception:
        logger.warning("Ask AI could not get an answer from the LLM; returning transcript excerpts", exc_info=True)
    return f"Based on the meeting transcripts, here is what I found regarding '{question}':\n\n{context[:500]}"
