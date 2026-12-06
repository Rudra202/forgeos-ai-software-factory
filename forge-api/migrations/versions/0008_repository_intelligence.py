"""Repository intelligence: analysis jobs, findings and evidence (Phase 5).

Additive only: three new tables, no change to existing tables or rows. Findings and evidence reference snapshot
paths/lines; no source content is copied. Downgrade drops exactly these tables.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('repository_analyses',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('analysis_version', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('progress', sa.Integer(), server_default='0', nullable=False),
    sa.Column('stage', sa.String(length=64), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('stats', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('ai_used', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name=op.f('ck_repository_analyses_status_valid')),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name=op.f('ck_repository_analyses_progress_range')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_repository_analyses_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_repository_analyses_requested_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['repository_snapshots.id'], name=op.f('fk_repository_analyses_snapshot_id_repository_snapshots'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_repository_analyses')),
    sa.UniqueConstraint('snapshot_id', 'analysis_version', name='uq_repository_analyses_snapshot_version')
    )
    op.create_index('ix_repository_analyses_project_created', 'repository_analyses', ['project_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_repository_analyses_snapshot_id'), 'repository_analyses', ['snapshot_id'], unique=False)
    op.create_index(op.f('ix_repository_analyses_status'), 'repository_analyses', ['status'], unique=False)
    op.create_table('analysis_findings',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('analysis_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('agent', sa.String(length=64), nullable=False),
    sa.Column('category', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('detail', sa.Text(), server_default='', nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.CheckConstraint("kind IN ('fact', 'inference', 'unknown', 'ai')", name=op.f('ck_analysis_findings_kind_valid')),
    sa.CheckConstraint('confidence BETWEEN 0 AND 1', name=op.f('ck_analysis_findings_confidence_range')),
    sa.ForeignKeyConstraint(['analysis_id'], ['repository_analyses.id'], name=op.f('fk_analysis_findings_analysis_id_repository_analyses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analysis_findings')),
    sa.UniqueConstraint('analysis_id', 'position', name='uq_analysis_findings_analysis_position')
    )
    op.create_index('ix_analysis_findings_analysis_category_position', 'analysis_findings', ['analysis_id', 'category', 'position'], unique=False)
    op.create_table('analysis_evidence',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('finding_id', sa.BigInteger(), nullable=False),
    sa.Column('analysis_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=True),
    sa.Column('line_start', sa.Integer(), nullable=True),
    sa.Column('line_end', sa.Integer(), nullable=True),
    sa.Column('analysis_type', sa.String(length=64), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('explanation', sa.String(length=500), nullable=False),
    sa.CheckConstraint('(line_start IS NULL AND line_end IS NULL) OR (line_start >= 1 AND line_end >= line_start)', name=op.f('ck_analysis_evidence_line_range_valid')),
    sa.CheckConstraint('path IS NOT NULL OR line_start IS NULL', name=op.f('ck_analysis_evidence_lines_need_path')),
    sa.ForeignKeyConstraint(['analysis_id'], ['repository_analyses.id'], name=op.f('fk_analysis_evidence_analysis_id_repository_analyses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['finding_id'], ['analysis_findings.id'], name=op.f('fk_analysis_evidence_finding_id_analysis_findings'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analysis_evidence'))
    )
    op.create_index(op.f('ix_analysis_evidence_analysis_id'), 'analysis_evidence', ['analysis_id'], unique=False)
    op.create_index(op.f('ix_analysis_evidence_finding_id'), 'analysis_evidence', ['finding_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_analysis_evidence_finding_id'), table_name='analysis_evidence')
    op.drop_index(op.f('ix_analysis_evidence_analysis_id'), table_name='analysis_evidence')
    op.drop_table('analysis_evidence')
    op.drop_index('ix_analysis_findings_analysis_category_position', table_name='analysis_findings')
    op.drop_table('analysis_findings')
    op.drop_index(op.f('ix_repository_analyses_status'), table_name='repository_analyses')
    op.drop_index(op.f('ix_repository_analyses_snapshot_id'), table_name='repository_analyses')
    op.drop_index('ix_repository_analyses_project_created', table_name='repository_analyses')
    op.drop_table('repository_analyses')
