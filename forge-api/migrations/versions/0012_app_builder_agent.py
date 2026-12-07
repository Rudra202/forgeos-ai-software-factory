"""App Builder 2.0: agent progress on app_versions, build events, preview lifecycle records.

Additive only:
* ``app_versions``: ten new columns, all nullable or with a server default, so existing rows stay valid
  (stage NULL, progress 0, empty lists, plan NULL, not improved, 0 model calls, not cancel-requested,
  source_version NULL). The status check is widened to allow ``'cancelled'``; a progress range check is added.
* New tables ``app_build_events`` and ``app_previews``.

Downgrade removes exactly these. Rows a newer API marked ``cancelled`` become ``failed`` (with an explanatory error
when none was recorded) so the original status check can be restored without deleting any version.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0012'
down_revision: str | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = "status IN ('queued', 'running', 'succeeded', 'failed')"
NEW_STATUSES = "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')"


def upgrade() -> None:
    op.add_column('app_versions', sa.Column('source_version', sa.Integer(), nullable=True))
    op.add_column('app_versions', sa.Column('stage', sa.String(length=16), nullable=True))
    op.add_column('app_versions', sa.Column('progress', sa.Integer(), server_default='0', nullable=False))
    op.add_column('app_versions', sa.Column('requirements', postgresql.JSONB(astext_type=sa.Text()),
                                            server_default='[]', nullable=False))
    op.add_column('app_versions', sa.Column('plan', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('app_versions', sa.Column('inspection', postgresql.JSONB(astext_type=sa.Text()),
                                            server_default='[]', nullable=False))
    op.add_column('app_versions', sa.Column('review', postgresql.JSONB(astext_type=sa.Text()),
                                            server_default='[]', nullable=False))
    op.add_column('app_versions', sa.Column('improved', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('app_versions', sa.Column('model_calls', sa.Integer(), server_default='0', nullable=False))
    op.add_column('app_versions', sa.Column('cancel_requested', sa.Boolean(), server_default='false', nullable=False))
    op.drop_constraint(op.f('ck_app_versions_status_valid'), 'app_versions', type_='check')
    op.create_check_constraint(op.f('ck_app_versions_status_valid'), 'app_versions', NEW_STATUSES)
    op.create_check_constraint(op.f('ck_app_versions_progress_range'), 'app_versions',
                               'progress >= 0 AND progress <= 100')

    op.create_table('app_build_events',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('version_id', sa.Uuid(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('stage', sa.String(length=16), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('level', sa.String(length=8), server_default='info', nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('simulated', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("level IN ('info', 'warning', 'error')", name=op.f('ck_app_build_events_level_valid')),
    sa.ForeignKeyConstraint(['version_id'], ['app_versions.id'], name=op.f('fk_app_build_events_version_id_app_versions'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_app_build_events')),
    sa.UniqueConstraint('version_id', 'seq', name='uq_app_build_events_version_seq')
    )

    op.create_table('app_previews',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('missing', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('url', sa.String(length=200), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('stopped_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('blocked', 'queued', 'starting', 'running', 'stopped', 'failed', 'expired')",
                       name=op.f('ck_app_previews_status_valid')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_app_previews_created_by_users'),
                            ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_app_previews_project_id_projects'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_app_previews'))
    )
    op.create_index('ix_app_previews_project_created', 'app_previews', ['project_id', 'created_at'], unique=False)
    op.create_index('ix_app_previews_status_expires', 'app_previews', ['status', 'expires_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_app_previews_status_expires', table_name='app_previews')
    op.drop_index('ix_app_previews_project_created', table_name='app_previews')
    op.drop_table('app_previews')
    op.drop_table('app_build_events')
    op.drop_constraint(op.f('ck_app_versions_progress_range'), 'app_versions', type_='check')
    op.drop_constraint(op.f('ck_app_versions_status_valid'), 'app_versions', type_='check')
    # Keep every version row: a cancelled build is a failed build to the 0011 schema.
    op.execute("UPDATE app_versions SET status = 'failed', error = COALESCE(error, 'Cancelled') "
               "WHERE status = 'cancelled'")
    op.create_check_constraint(op.f('ck_app_versions_status_valid'), 'app_versions', OLD_STATUSES)
    for column in ('cancel_requested', 'model_calls', 'improved', 'review', 'inspection', 'plan', 'requirements',
                   'progress', 'stage', 'source_version'):
        op.drop_column('app_versions', column)
