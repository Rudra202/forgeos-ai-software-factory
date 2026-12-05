"""Composite indexes for run-history paging and event polling.

Additive only; the existing single-column indexes stay.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_workflow_runs_project_id_created_at_id", "workflow_runs",
                    ["project_id", "created_at", "id"])
    op.create_index("ix_run_events_run_id_id", "run_events", ["run_id", "id"])


def downgrade() -> None:
    op.drop_index("ix_run_events_run_id_id", table_name="run_events")
    op.drop_index("ix_workflow_runs_project_id_created_at_id", table_name="workflow_runs")
