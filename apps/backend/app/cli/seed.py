"""Idempotent first-run seed: ``python -m app.cli.seed``.

* Creates the owner account and default workspace from MEETINGMIND_SEED_* (only when no user exists).
* Adds one clearly labelled sample meeting (transcript, summary, action items, decisions, embeddings)
  so the console, search and RAG have something to show on a fresh install.

Re-running is safe: it never overwrites or duplicates anything. Passwords come from the environment and
are never logged.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import hash_password, verify_password
from app.db.session import AsyncSessionLocal
from app.models.ai import SummaryVersion
from app.models.auth import RefreshToken
from app.models.enums import (
    ActionItemStatus,
    MeetingSourceApp,
    MeetingSourceType,
    MeetingStatus,
    OutputOrigin,
    SummaryKind,
    SummaryStatus,
    WorkspaceRole,
)
from app.models.meeting import ActionItem, Decision, Meeting, MeetingParticipant, TranscriptChunk, TranscriptSegment
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMembership
from app.services.auth import BootstrapClosedError, SqlAlchemyAuthRepository
from app.services.embedding import chunk_transcript
from app.services.embedding_deps import get_embedding_service

logger = logging.getLogger("meetingmind.seed")

SAMPLE_TITLE = "Sample: Sprint planning"
MIN_PASSWORD_LENGTH = 12
# Demo playback needs the recordings kept; a workspace without a retention period deletes them.
DEMO_RETENTION_DAYS = 30

# (speaker, text). Each line is spoken in roughly 12 s slots.
SAMPLE_TRANSCRIPT: list[tuple[str, str]] = [
    ("Maya", "Okay, let's start. The main goal this sprint is to ship the search feature before the demo on the twentieth."),
    ("Dev", "Backend search is nearly done. I still need to add the pgvector index and write the migration for it."),
    ("Maya", "Good. Priya, where are we on the transcript UI?"),
    ("Priya", "The transcript view renders, but long meetings scroll badly. I'm switching to a virtualized list this week."),
    (
        "Maya",
        "Let's decide something: we will use HNSW rather than IVFFlat for the vector index, because recall matters more than build time.",
    ),
    ("Dev", "Agreed. I'll benchmark both on the seeded data and put the numbers in the pull request."),
    ("Priya", "One risk: the demo laptop has no GPU, so transcription has to run on the CPU with the small Whisper model."),
    ("Maya", "Then the action is on Dev to confirm the base model transcribes a one-minute clip in under a minute."),
    ("Maya", "We also decided to freeze new features on the fifteenth. After that it's only bug fixes and the deployment guide."),
    ("Priya", "I'll write the deployment guide and record the walkthrough video by the eighteenth."),
]


async def _bootstrap_owner(settings: Settings) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Create the owner + default workspace if the database has no users. Returns (user_id, workspace_id)."""
    if not settings.seed_admin_email or settings.seed_admin_password is None:
        logger.info("MEETINGMIND_SEED_ADMIN_EMAIL/PASSWORD not set; skipping account creation (use the console's first-run setup)")
        return None
    password = settings.seed_admin_password.get_secret_value()
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"MEETINGMIND_SEED_ADMIN_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters")

    async with AsyncSessionLocal() as session:
        try:
            user = await SqlAlchemyAuthRepository(session).bootstrap_owner(
                email=settings.seed_admin_email.strip().lower(),
                full_name=settings.seed_admin_name,
                password_hash=hash_password(password),
                workspace_name=settings.seed_workspace_name,
                workspace_slug=settings.seed_workspace_slug,
            )
        except BootstrapClosedError:
            logger.info("Users already exist; not creating the owner account")
            return None
        membership = (await session.execute(select(WorkspaceMembership).where(WorkspaceMembership.user_id == user.id))).scalar_one()
        logger.info("Created owner %s and workspace %s", user.email, settings.seed_workspace_slug)
        return user.id, membership.workspace_id


async def _first_owner(workspace_hint: uuid.UUID | None) -> tuple[uuid.UUID, uuid.UUID] | None:
    async with AsyncSessionLocal() as session:
        stmt = select(WorkspaceMembership).join(Workspace).order_by(Workspace.is_default.desc(), WorkspaceMembership.created_at)
        if workspace_hint is not None:
            stmt = stmt.where(WorkspaceMembership.workspace_id == workspace_hint)
        membership = (await session.execute(stmt.limit(1))).scalar_one_or_none()
        return (membership.user_id, membership.workspace_id) if membership else None


async def _seed_demo_viewer(settings: Settings, workspace_id: uuid.UUID) -> None:
    """Keep recordings in the demo workspace and give it a read-only account with the configured password.

    Running again with a different password changes it and signs out everyone using the old one.
    """
    email = settings.demo_viewer_email.strip().lower()
    password = settings.demo_viewer_password.get_secret_value() if settings.demo_viewer_password else ""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"MEETINGMIND_DEMO_VIEWER_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters")
    if email == (settings.seed_admin_email or "").strip().lower():
        raise SystemExit("MEETINGMIND_DEMO_VIEWER_EMAIL must differ from the admin's email")

    async with AsyncSessionLocal() as session:
        workspace = (await session.execute(select(Workspace).where(Workspace.id == workspace_id))).scalar_one()
        if workspace.raw_audio_retention_days is None:
            workspace.raw_audio_retention_days = DEMO_RETENTION_DAYS

        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(email=email, full_name="Demo viewer", password_hash=hash_password(password))
            session.add(user)
            await session.flush()
            logger.info("Created the read-only demo viewer")
        elif user.password_hash is None or not verify_password(password, user.password_hash):
            user.password_hash = hash_password(password)
            await session.execute(
                update(RefreshToken)
                .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
            logger.info("Changed the demo viewer's password and ended its sessions")

        stmt = select(WorkspaceMembership).where(WorkspaceMembership.user_id == user.id, WorkspaceMembership.workspace_id == workspace_id)
        membership = (await session.execute(stmt)).scalar_one_or_none()
        if membership is None:
            session.add(WorkspaceMembership(user_id=user.id, workspace_id=workspace_id, role=WorkspaceRole.VIEWER))
        else:
            membership.role = WorkspaceRole.VIEWER
        await session.commit()


async def _seed_sample_meeting(settings: Settings, user_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    async with AsyncSessionLocal() as session:
        existing = await session.execute(select(Meeting.id).where(Meeting.workspace_id == workspace_id, Meeting.title == SAMPLE_TITLE))
        if existing.first() is not None:
            logger.info("Sample meeting already present")
            return

        started = datetime.now(UTC) - timedelta(days=1)
        meeting = Meeting(
            workspace_id=workspace_id,
            created_by_user_id=user_id,
            title=SAMPLE_TITLE,
            status=MeetingStatus.COMPLETED,
            source_type=MeetingSourceType.EXTENSION_CAPTURE,
            source_app=MeetingSourceApp.GOOGLE_MEET,
            started_at=started,
            ended_at=started + timedelta(seconds=len(SAMPLE_TRANSCRIPT) * 12),
            duration_seconds=len(SAMPLE_TRANSCRIPT) * 12,
        )
        session.add(meeting)
        await session.flush()

        client_instance = uuid.uuid4()
        segments: list[TranscriptSegment] = []
        for index, (speaker, text) in enumerate(SAMPLE_TRANSCRIPT):
            segment = TranscriptSegment(
                workspace_id=workspace_id,
                meeting_id=meeting.id,
                client_instance_id=client_instance,
                speaker_label=speaker.upper(),
                speaker_name=speaker,
                start_time=index * 12.0,
                end_time=index * 12.0 + 11.0,
                sequence_number=index,
                text=text,
                language="en",
            )
            segments.append(segment)
            session.add(segment)
        for speaker in dict.fromkeys(name for name, _ in SAMPLE_TRANSCRIPT):
            session.add(
                MeetingParticipant(
                    workspace_id=workspace_id,
                    meeting_id=meeting.id,
                    display_name=speaker,
                    first_seen_at=started,
                    last_seen_at=meeting.ended_at or started,
                )
            )

        summary = SummaryVersion(
            workspace_id=workspace_id,
            meeting_id=meeting.id,
            version=1,
            kind=SummaryKind.FINAL,
            executive_summary=(
                "The team planned the sprint around shipping search before the demo on the twentieth. "
                "They chose HNSW over IVFFlat for the vector index, agreed to run transcription on CPU with the "
                "base Whisper model, and set a feature freeze for the fifteenth."
            ),
            key_points=[
                "Search ships before the demo on the twentieth",
                "HNSW chosen over IVFFlat: recall matters more than build time",
                "Demo hardware has no GPU, so Whisper base on CPU",
                "Feature freeze on the fifteenth; afterwards only fixes and docs",
            ],
            status=SummaryStatus.CURRENT,
        )
        session.add(summary)
        await session.flush()
        meeting.current_summary_version_id = summary.id

        for text, assignee, days in [
            ("Benchmark HNSW and IVFFlat on the seeded data and post the numbers in the pull request", "Dev", 3),
            ("Confirm the base Whisper model transcribes a one-minute clip in under a minute on CPU", "Dev", 2),
            ("Write the deployment guide and record the walkthrough video", "Priya", 5),
        ]:
            session.add(
                ActionItem(
                    workspace_id=workspace_id,
                    meeting_id=meeting.id,
                    text=text,
                    assignee_name=assignee,
                    due_date=started + timedelta(days=days),
                    status=ActionItemStatus.OPEN,
                    origin=OutputOrigin.USER,
                )
            )
        for title, text in [
            ("Use HNSW for the vector index", "Use HNSW rather than IVFFlat because recall matters more than build time."),
            ("Feature freeze on the fifteenth", "No new features after the fifteenth; only bug fixes and the deployment guide."),
        ]:
            session.add(Decision(workspace_id=workspace_id, meeting_id=meeting.id, title=title, text=text, origin=OutputOrigin.USER))
        await session.flush()

        await _add_embeddings(settings, session, workspace_id, meeting.id, segments)
        await session.commit()
        logger.info("Seeded sample meeting %s", meeting.id)


async def _add_embeddings(
    settings: Settings, session: AsyncSession, workspace_id: uuid.UUID, meeting_id: uuid.UUID, segments: list[TranscriptSegment]
) -> None:
    """Embed with the configured provider; if it is not reachable yet, seed without search vectors."""
    seg_dicts = [
        {
            "id": str(s.id),
            "text": s.text,
            "speaker_label": s.speaker_name or s.speaker_label,
            "start_time": s.start_time,
            "end_time": s.end_time,
        }
        for s in segments
    ]
    chunks = chunk_transcript(seg_dicts, chunk_size=4, overlap=1)
    try:
        vectors = await get_embedding_service(settings).embed_texts([c["text"] for c in chunks])
    except Exception as exc:
        logger.warning("Embedding provider unavailable (%s); sample meeting seeded without semantic-search vectors", type(exc).__name__)
        return
    for chunk, vector in zip(chunks, vectors, strict=True):
        session.add(
            TranscriptChunk(
                workspace_id=workspace_id,
                meeting_id=meeting_id,
                first_segment_id=uuid.UUID(chunk["first_segment_id"]),
                last_segment_id=uuid.UUID(chunk["last_segment_id"]),
                text=chunk["text"],
                start_time=chunk["start_time"],
                end_time=chunk["end_time"],
                content_hash=chunk["content_hash"],
                chunker_version=chunk["chunker_version"],
                embedding_model=settings.embedding_model,
                embedding_dimensions=settings.embedding_dimensions,
                embedding=vector,
            )
        )


async def run(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    created = await _bootstrap_owner(settings)
    if settings.demo_viewer_email:
        owner = await _first_owner(created[1] if created else None)
        if owner is None:
            raise SystemExit("Demo mode needs MEETINGMIND_SEED_ADMIN_EMAIL and MEETINGMIND_SEED_ADMIN_PASSWORD")
        await _seed_demo_viewer(settings, owner[1])
    if settings.seed_sample_meeting:
        target = await _first_owner(created[1] if created else None)
        if target is None:
            logger.info("No workspace yet; skipping the sample meeting")
        else:
            await _seed_sample_meeting(settings, *target)


def main() -> None:
    configure_logging(get_settings())
    logging.getLogger("meetingmind.seed").setLevel(logging.INFO)
    asyncio.run(run())
    sys.stdout.flush()


if __name__ == "__main__":
    main()
