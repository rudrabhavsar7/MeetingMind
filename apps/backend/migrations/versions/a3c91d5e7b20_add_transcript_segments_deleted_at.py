"""add transcript_segments.deleted_at

The TranscriptSegment model declares a soft-delete timestamp that no earlier
migration created (caught by `alembic check`).

Revision ID: a3c91d5e7b20
Revises: f7f4ecb2373b
Create Date: 2026-12-15 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3c91d5e7b20"
down_revision: str | None = "f7f4ecb2373b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("transcript_segments", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("transcript_segments", "deleted_at")
