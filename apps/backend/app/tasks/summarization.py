from __future__ import annotations

import logging
import uuid

from app.tasks.base import PermanentTaskError, PipelineTask
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    base=PipelineTask,
    name="app.tasks.summarization.generate_summary",
    stage="summarization",
    error_code="SUMMARIZATION_FAILED",
)
def generate_summary(self, meeting_id: str, workspace_id: str) -> dict[str, object]:
    import asyncio
    from datetime import timedelta

    from sqlalchemy import func, select, update

    from app.core.config import get_settings
    from app.db.session import AsyncSessionLocal
    from app.models.ai import SummaryVersion as SummaryVersionModel
    from app.models.base import utc_now
    from app.models.enums import ActionItemStatus, MeetingStatus, OutputOrigin, SummaryKind, SummaryStatus
    from app.models.meeting import ActionItem, Decision, Meeting, TranscriptSegment
    from app.services.ai import MockLLMService, OllamaLLMService, OpenAILLMService
    from app.tasks.events import emit

    settings = get_settings()
    mid = uuid.UUID(meeting_id)
    wid = uuid.UUID(workspace_id)
    # A redelivery or retry keeps its task id, so the id says whether this request already has its version.
    task_id = self.request.id
    already_stored = select(SummaryVersionModel.id).where(SummaryVersionModel.meeting_id == mid, SummaryVersionModel.task_id == task_id)

    async def _run():
        async with AsyncSessionLocal() as session:
            meeting = await session.get(Meeting, mid)
            if not meeting:
                return {"status": "error", "detail": "meeting_not_found"}
            if task_id and await session.scalar(already_stored):
                return {"status": "skipped", "detail": "already_summarized"}

            # Regenerating a finished meeting must not move it back to "processing".
            if meeting.status != MeetingStatus.COMPLETED:
                meeting.status = MeetingStatus.ANALYZING
            await session.commit()
            emit(meeting_id, "summarization_started")

            llm: MockLLMService | OllamaLLMService | OpenAILLMService
            if settings.use_mock_ai or settings.llm_provider == "mock":
                llm = MockLLMService()
            elif settings.llm_provider == "ollama":
                llm = OllamaLLMService(model=settings.llm_model, base_url=settings.llm_base_url or "http://localhost:11434")
            else:
                api_key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
                llm = OpenAILLMService(model=settings.llm_model, api_key=api_key)

            seg_stmt = select(TranscriptSegment).where(TranscriptSegment.meeting_id == mid).order_by(TranscriptSegment.start_time)
            result = await session.execute(seg_stmt)
            segments = list(result.scalars().all())
            if not segments:
                # Asked to summarise nothing, a model invents a meeting.
                raise PermanentTaskError("No speech was transcribed", code="EMPTY_TRANSCRIPT")
            transcript_text = "\n".join(f"[{s.speaker_label}] {s.text}" for s in segments)

            summary = await llm.generate_summary(mid, transcript_text)
            action_items = await llm.extract_action_items(mid, transcript_text)
            decisions = await llm.extract_decisions(mid, transcript_text)

            # Earlier versions and their citations are kept (FR-028); the new one becomes current.
            # The row lock makes a concurrent duplicate wait, then find the version already stored.
            await session.refresh(meeting, with_for_update=True)
            if task_id and await session.scalar(already_stored):
                return {"status": "skipped", "detail": "already_summarized"}
            latest_version = 1 + (
                await session.scalar(select(func.max(SummaryVersionModel.version)).where(SummaryVersionModel.meeting_id == mid)) or 0
            )
            await session.execute(
                update(SummaryVersionModel)
                .where(SummaryVersionModel.meeting_id == mid, SummaryVersionModel.status == SummaryStatus.CURRENT)
                .values(status=SummaryStatus.SUPERSEDED)
            )

            # Action items and decisions have no versions: the model's untouched ones are retired with
            # deleted_at, which hides them and keeps the rows and citations.
            untouched = timedelta(milliseconds=10)
            now = utc_now()
            await session.execute(
                update(ActionItem)
                .where(
                    ActionItem.meeting_id == mid,
                    ActionItem.origin == OutputOrigin.AI,
                    ActionItem.status == ActionItemStatus.OPEN,
                    ActionItem.updated_by_user_id.is_(None),
                    ActionItem.deleted_at.is_(None),
                    ActionItem.updated_at <= ActionItem.created_at + untouched,
                )
                .values(deleted_at=now, updated_at=now)
            )
            await session.execute(
                update(Decision)
                .where(
                    Decision.meeting_id == mid,
                    Decision.origin == OutputOrigin.AI,
                    Decision.updated_by_user_id.is_(None),
                    Decision.deleted_at.is_(None),
                    Decision.updated_at <= Decision.created_at + untouched,
                )
                .values(deleted_at=now, updated_at=now)
            )
            kept_actions = set(
                await session.scalars(select(ActionItem.text).where(ActionItem.meeting_id == mid, ActionItem.deleted_at.is_(None)))
            )
            kept_decisions = set(
                await session.scalars(select(Decision.text).where(Decision.meeting_id == mid, Decision.deleted_at.is_(None)))
            )

            sv = SummaryVersionModel(
                workspace_id=wid,
                meeting_id=mid,
                version=latest_version,
                id=uuid.uuid4(),
                kind=SummaryKind.FINAL,
                executive_summary=summary.executive_summary,
                key_points=summary.key_points if hasattr(summary, "key_points") else [],
                status=SummaryStatus.CURRENT,
                task_id=task_id,
            )
            session.add(sv)
            await session.flush()  # the meeting is about to point at this row

            for ai in action_items:
                if ai.text in kept_actions:
                    continue
                ai.workspace_id = wid
                ai.meeting_id = mid
                ai.created_at = ai.updated_at = now
                session.add(ai)
            for dec in decisions:
                if dec.text in kept_decisions:
                    continue
                dec.workspace_id = wid
                dec.meeting_id = mid
                dec.created_at = dec.updated_at = now
                session.add(dec)

            meeting.current_summary_version_id = sv.id
            # The embedding step marks the meeting completed, once it can be searched.
            await session.commit()
            emit(meeting_id, "summarization_completed", action_items=len(action_items), decisions=len(decisions))

            return {
                "status": "completed",
                "meeting_id": meeting_id,
                "summary_version": latest_version,
                "action_items_count": len(action_items),
                "decisions_count": len(decisions),
            }

    return asyncio.get_event_loop().run_until_complete(_run())
