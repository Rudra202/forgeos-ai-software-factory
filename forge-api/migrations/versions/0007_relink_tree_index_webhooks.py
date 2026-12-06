"""Repository relinking history, scalable snapshot trees and webhook deliveries (Phase 4.2).

* ``project_repositories``: ``auto_ingest``, ``unlinked_at``, ``unlinked_by``. The one-link-per-project
  unique constraint becomes a partial unique index over *active* links, so unlinked rows (and their
  snapshots) are kept as history.
* ``snapshot_files.parent`` + index, and the new ``snapshot_directories`` table, for indexed, paginated
  directory listing. Both are **backfilled** from existing snapshot file paths.
* ``github_webhook_deliveries``: one row per received delivery id (idempotency / replay protection).

Additive: no existing row is deleted or rewritten except the backfilled ``parent`` values. The downgrade
refuses (rather than deleting history) while any project has more than one repository row.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "github_webhook_deliveries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("delivery_id", sa.String(length=64), nullable=False),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=True),
        sa.Column("installation_id", sa.BigInteger(), nullable=True),
        sa.Column("repository_id", sa.BigInteger(), nullable=True),
        sa.Column("outcome", sa.String(length=64), server_default="received", nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_github_webhook_deliveries")),
        sa.UniqueConstraint("delivery_id", name=op.f("uq_github_webhook_deliveries_delivery_id")),
    )
    op.create_index(op.f("ix_github_webhook_deliveries_received_at"), "github_webhook_deliveries", ["received_at"])

    op.create_table(
        "snapshot_directories",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.String(length=1024), nullable=False),
        sa.Column("parent", sa.String(length=1024), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["repository_snapshots.id"],
                                name=op.f("fk_snapshot_directories_snapshot_id_repository_snapshots"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snapshot_directories")),
        sa.UniqueConstraint("snapshot_id", "path", name="uq_snapshot_directories_snapshot_path"),
    )
    op.create_index("ix_snapshot_directories_snapshot_parent_path", "snapshot_directories",
                    ["snapshot_id", "parent", "path"])

    op.add_column("project_repositories", sa.Column("auto_ingest", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("project_repositories", sa.Column("unlinked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("project_repositories", sa.Column("unlinked_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_project_repositories_unlinked_by_users"), "project_repositories", "users",
                          ["unlinked_by"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_project_repositories_project_id"), "project_repositories", ["project_id"])
    op.create_index("ux_project_repositories_active_project", "project_repositories", ["project_id"], unique=True,
                    postgresql_where=sa.text("unlinked_at IS NULL"))
    op.drop_constraint(op.f("uq_project_repositories_project_id"), "project_repositories", type_="unique")

    op.add_column("snapshot_files", sa.Column("parent", sa.String(length=1024), server_default="", nullable=False))
    # Backfill: the directory part of each existing path ("" for root files).
    op.execute("UPDATE snapshot_files SET parent = regexp_replace(path, '/[^/]*$', '') WHERE position('/' in path) > 0")
    op.create_index("ix_snapshot_files_snapshot_parent_path", "snapshot_files", ["snapshot_id", "parent", "path"])
    # Backfill: every ancestor directory of every existing file.
    op.execute("""
        INSERT INTO snapshot_directories (snapshot_id, path, parent)
        SELECT DISTINCT f.snapshot_id,
               array_to_string(parts[1:n], '/'),
               coalesce(array_to_string(parts[1:n - 1], '/'), '')
        FROM snapshot_files f
        CROSS JOIN LATERAL (SELECT string_to_array(f.path, '/') AS parts) p
        CROSS JOIN LATERAL generate_series(1, array_length(p.parts, 1) - 1) AS n
    """)


def downgrade() -> None:
    bind = op.get_bind()
    duplicated = bind.execute(sa.text(
        "SELECT count(*) FROM (SELECT project_id FROM project_repositories GROUP BY project_id HAVING count(*) > 1) d"
    )).scalar()
    if duplicated:
        raise RuntimeError(
            f"Refusing to downgrade 0007: {duplicated} project(s) have repository link history (unlinked rows). "
            "Downgrading would require deleting that history; resolve it manually first.")
    op.drop_index("ix_snapshot_files_snapshot_parent_path", table_name="snapshot_files")
    op.drop_column("snapshot_files", "parent")
    op.create_unique_constraint(op.f("uq_project_repositories_project_id"), "project_repositories", ["project_id"])
    op.drop_index("ux_project_repositories_active_project", table_name="project_repositories")
    op.drop_index(op.f("ix_project_repositories_project_id"), table_name="project_repositories")
    op.drop_constraint(op.f("fk_project_repositories_unlinked_by_users"), "project_repositories", type_="foreignkey")
    op.drop_column("project_repositories", "unlinked_by")
    op.drop_column("project_repositories", "unlinked_at")
    op.drop_column("project_repositories", "auto_ingest")
    op.drop_index("ix_snapshot_directories_snapshot_parent_path", table_name="snapshot_directories")
    op.drop_table("snapshot_directories")
    op.drop_index(op.f("ix_github_webhook_deliveries_received_at"), table_name="github_webhook_deliveries")
    op.drop_table("github_webhook_deliveries")
