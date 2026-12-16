"""Record on the meeting that processing was asked for, before it is queued.

Revision ID: b8e2f4a1c907
Revises: a3c91d5e7b20
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "b8e2f4a1c907"
down_revision: str | None = "a3c91d5e7b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("meetings", sa.Column("processing_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("meetings", sa.Column("processing_queued_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("meetings", sa.Column("processing_input_key", sa.String(2048), nullable=True))
    op.add_column("meetings", sa.Column("processing_requeues", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    for name in ("processing_requeues", "processing_input_key", "processing_queued_at", "processing_requested_at"):
        op.drop_column("meetings", name)
