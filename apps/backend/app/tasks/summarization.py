from __future__ import annotations

import logging
import uuid

from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="app.tasks.summarization.generate_summary", max_retries=3)
def generate_summary(self, meeting_id: str, workspace_id: str) -> dict[str, object]:
    import asyncio
    from datetime import timedelta

    from sqlalchemy import delete, func, select

    from app.core.config import get_settings
    from app.db.session import AsyncSessionLocal
    from app.models.ai import SummaryVersion as SummaryVersionModel
    from app.models.enums import MeetingStatus, SummaryKind, SummaryStatus
    from app.models.base import utc_now
    from app.models.enums import ActionItemStatus, OutputOrigin
    from app.models.meeting import ActionItem, Decision, Meeting, TranscriptSegment
    from app.services.ai import MockLLMService, OllamaLLMService, OpenAILLMService
    from app.tasks.events import emit, emit_failure

    settings = get_settings()
    mid = uuid.UUID(meeting_id)
    wid = uuid.UUID(workspace_id)

    async def _run():
        async with AsyncSessionLocal() as session:
            meeting = await session.get(Meeting, mid)
            if not meeting:
                return {"status": "error", "detail": "meeting_not_found"}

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

            try:
                seg_stmt = select(TranscriptSegment).where(TranscriptSegment.meeting_id == mid).order_by(TranscriptSegment.start_time)
                result = await session.execute(seg_stmt)
                segments = list(result.scalars().all())
                transcript_text = "\n".join(f"[{s.speaker_label}] {s.text}" for s in segments)

                summary = await llm.generate_summary(mid, transcript_text)
                action_items = await llm.extract_action_items(mid, transcript_text)
                decisions = await llm.extract_decisions(mid, transcript_text)

                # Replace the previous run's output in one transaction, keeping anything a user wrote or
                # changed. The row lock makes a concurrent duplicate wait instead of adding a second copy.
                await session.refresh(meeting, with_for_update=True)
                latest_version = 1 + (
                    await session.scalar(select(func.max(SummaryVersionModel.version)).where(SummaryVersionModel.meeting_id == mid)) or 0
                )
                meeting.current_summary_version_id = None
                await session.execute(
                    delete(SummaryVersionModel).where(
                        SummaryVersionModel.meeting_id == mid,
                        SummaryVersionModel.kind != SummaryKind.USER_EDITED,
                        SummaryVersionModel.edited_by_user_id.is_(None),
                    )
                )
                user_summary = await session.scalar(
                    select(SummaryVersionModel.id).where(
                        SummaryVersionModel.meeting_id == mid, SummaryVersionModel.status == SummaryStatus.CURRENT
                    )
                )

                # Rows nothing has touched since they were inserted are the model's own and replaceable.
                untouched = timedelta(milliseconds=10)
                await session.execute(
                    delete(ActionItem).where(
                        ActionItem.meeting_id == mid,
                        ActionItem.origin == OutputOrigin.AI,
                        ActionItem.status == ActionItemStatus.OPEN,
                        ActionItem.updated_by_user_id.is_(None),
                        ActionItem.deleted_at.is_(None),
                        ActionItem.updated_at <= ActionItem.created_at + untouched,
                    )
                )
                await session.execute(
                    delete(Decision).where(
                        Decision.meeting_id == mid,
                        Decision.origin == OutputOrigin.AI,
                        Decision.updated_by_user_id.is_(None),
                        Decision.deleted_at.is_(None),
                        Decision.updated_at <= Decision.created_at + untouched,
                    )
                )
                kept_actions = set(await session.scalars(select(ActionItem.text).where(ActionItem.meeting_id == mid)))
                kept_decisions = set(await session.scalars(select(Decision.text).where(Decision.meeting_id == mid)))

                sv = SummaryVersionModel(
                    workspace_id=wid,
                    meeting_id=mid,
                    version=latest_version,
                    kind=SummaryKind.FINAL,
                    executive_summary=summary.executive_summary,
                    key_points=summary.key_points if hasattr(summary, "key_points") else [],
                    status=SummaryStatus.SUPERSEDED if user_summary else SummaryStatus.CURRENT,
                )
                session.add(sv)

                now = utc_now()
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
                meeting.status = MeetingStatus.COMPLETED
                await session.commit()
                emit(meeting_id, "summarization_completed", action_items=len(action_items), decisions=len(decisions))

                return {
                    "status": "completed",
                    "meeting_id": meeting_id,
                    "summary_version": latest_version,
                    "action_items_count": len(action_items),
                    "decisions_count": len(decisions),
                }
            except Exception as exc:
                meeting.status = MeetingStatus.FAILED
                meeting.last_error_code = "SUMMARIZATION_FAILED"
                meeting.last_error_message = str(exc)[:500]
                await session.commit()
                logger.exception("Summarization failed for meeting %s", meeting_id)
                emit_failure(self, meeting_id, "summarization", "SUMMARIZATION_FAILED")
                raise self.retry(exc=exc, countdown=60) from exc

    return asyncio.get_event_loop().run_until_complete(_run())
