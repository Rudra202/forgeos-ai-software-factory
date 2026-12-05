"""Step input snapshots and run retry metadata.

Adds ``step_runs.input`` (what a step was given: its static params and the earlier steps whose results
it received) and ``workflow_runs.retry_count`` / ``last_retried_at``. Additive and nullable or
defaulted, so existing rows stay valid and the API keeps working on older rows (``input`` is null).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("step_runs", sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("workflow_runs", sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("workflow_runs", sa.Column("last_retried_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_runs", "last_retried_at")
    op.drop_column("workflow_runs", "retry_count")
    op.drop_column("step_runs", "input")
