"""Engineering execution: tasks, plan versions, proposed patches, reviews, validation, approvals (Phase 6).

Additive only: ten new tables, no change to existing tables or rows. Patches are stored proposals and are never
applied. ``patch_validation_results.executed_code`` is constrained to false. Downgrade drops exactly these tables.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('engineering_tasks',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=24), server_default='draft', nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('current_plan_version', sa.Integer(), nullable=True),
    sa.Column('current_patch_version', sa.Integer(), nullable=True),
    sa.Column('client_request_id', sa.Uuid(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('draft', 'planning', 'awaiting_review', 'changes_proposed', 'awaiting_approval', 'approved', 'rejected', 'cancelled')", name=op.f('ck_engineering_tasks_status_valid')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_engineering_tasks_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_engineering_tasks_project_id_projects'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_engineering_tasks')),
    sa.UniqueConstraint('project_id', 'client_request_id', name='uq_engineering_tasks_client_request')
    )
    op.create_index('ix_engineering_tasks_project_created', 'engineering_tasks', ['project_id', 'created_at'], unique=False)
    op.create_table('engineering_task_events',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('actor_id', sa.Uuid(), nullable=True),
    sa.Column('kind', sa.String(length=48), nullable=False),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], name=op.f('fk_engineering_task_events_actor_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_engineering_task_events_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_engineering_task_events'))
    )
    op.create_index('ix_engineering_task_events_task_id', 'engineering_task_events', ['task_id', 'id'], unique=False)
    op.create_table('engineering_jobs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('workflow_key', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('stage', sa.String(length=64), nullable=True),
    sa.Column('progress', sa.Integer(), server_default='0', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('task_version', sa.Integer(), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=True),
    sa.Column('plan_version', sa.Integer(), nullable=True),
    sa.Column('patch_version', sa.Integer(), nullable=True),
    sa.Column('steps', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('client_request_id', sa.Uuid(), nullable=True),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("kind IN ('plan', 'patch', 'review')", name=op.f('ck_engineering_jobs_kind_valid')),
    sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name=op.f('ck_engineering_jobs_status_valid')),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name=op.f('ck_engineering_jobs_progress_range')),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_engineering_jobs_requested_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['repository_snapshots.id'], name=op.f('fk_engineering_jobs_snapshot_id_repository_snapshots'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_engineering_jobs_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_engineering_jobs')),
    sa.UniqueConstraint('task_id', 'client_request_id', name='uq_engineering_jobs_client_request')
    )
    op.create_index('ix_engineering_jobs_status_created', 'engineering_jobs', ['status', 'created_at'], unique=False)
    op.create_index('ix_engineering_jobs_task_created', 'engineering_jobs', ['task_id', 'created_at'], unique=False)
    op.create_index('uq_engineering_jobs_active', 'engineering_jobs', ['task_id'], unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.create_table('task_plan_versions',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('task_version', sa.Integer(), nullable=False),
    sa.Column('understanding', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('plan', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('plan_review', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('engine_version', sa.String(length=16), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_task_plan_versions_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['repository_snapshots.id'], name=op.f('fk_task_plan_versions_snapshot_id_repository_snapshots'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_task_plan_versions_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_task_plan_versions')),
    sa.UniqueConstraint('task_id', 'version', name='uq_task_plan_versions_version')
    )
    op.create_table('implementation_steps',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=8), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('layer', sa.String(length=16), nullable=False),
    sa.Column('complexity', sa.String(length=8), nullable=False),
    sa.Column('requirement_keys', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('depends_on', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('files', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('risks', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('tests', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('completion_criteria', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('dependency_evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.CheckConstraint("complexity IN ('low', 'medium', 'high')", name=op.f('ck_implementation_steps_complexity_valid')),
    sa.ForeignKeyConstraint(['plan_version_id'], ['task_plan_versions.id'], name=op.f('fk_implementation_steps_plan_version_id_task_plan_versions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_implementation_steps')),
    sa.UniqueConstraint('plan_version_id', 'key', name='uq_implementation_steps_key')
    )
    op.create_table('proposed_patches',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('parent_version', sa.Integer(), nullable=True),
    sa.Column('generator', sa.String(length=16), nullable=False),
    sa.Column('simulated', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('summary', sa.Text(), nullable=False),
    sa.Column('notes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('rejected', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=True),
    sa.Column('base_commit_sha', sa.String(length=40), nullable=False),
    sa.Column('review_status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("generator IN ('ai', 'placeholder', 'manual')", name=op.f('ck_proposed_patches_generator_valid')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_proposed_patches_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['plan_version_id'], ['task_plan_versions.id'], name=op.f('fk_proposed_patches_plan_version_id_task_plan_versions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['repository_snapshots.id'], name=op.f('fk_proposed_patches_snapshot_id_repository_snapshots'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_proposed_patches_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_proposed_patches')),
    sa.UniqueConstraint('task_id', 'version', name='uq_proposed_patches_version')
    )
    op.create_index(op.f('ix_proposed_patches_plan_version_id'), 'proposed_patches', ['plan_version_id'], unique=False)
    op.create_table('task_requirements',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=8), nullable=False),
    sa.Column('kind', sa.String(length=24), nullable=False),
    sa.Column('origin', sa.String(length=16), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('source', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.CheckConstraint("origin IN ('explicit', 'inferred')", name=op.f('ck_task_requirements_origin_valid')),
    sa.ForeignKeyConstraint(['plan_version_id'], ['task_plan_versions.id'], name=op.f('fk_task_requirements_plan_version_id_task_plan_versions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_task_requirements_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_task_requirements')),
    sa.UniqueConstraint('plan_version_id', 'key', name='uq_task_requirements_key')
    )
    op.create_index('ix_task_requirements_task', 'task_requirements', ['task_id'], unique=False)
    op.create_table('approval_records',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('patch_id', sa.Uuid(), nullable=False),
    sa.Column('plan_version', sa.Integer(), nullable=False),
    sa.Column('patch_version', sa.Integer(), nullable=False),
    sa.Column('patch_digest', sa.String(length=64), nullable=False),
    sa.Column('decision', sa.String(length=16), nullable=False),
    sa.Column('comment', sa.Text(), nullable=False),
    sa.Column('decided_by', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('invalidated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('invalidated_reason', sa.Text(), nullable=True),
    sa.CheckConstraint("decision IN ('approved', 'rejected')", name=op.f('ck_approval_records_decision_valid')),
    sa.ForeignKeyConstraint(['decided_by'], ['users.id'], name=op.f('fk_approval_records_decided_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['patch_id'], ['proposed_patches.id'], name=op.f('fk_approval_records_patch_id_proposed_patches'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_approval_records_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_approval_records'))
    )
    op.create_index(op.f('ix_approval_records_patch_id'), 'approval_records', ['patch_id'], unique=False)
    op.create_index('ix_approval_records_task_decided', 'approval_records', ['task_id', 'decided_at'], unique=False)
    op.create_table('patch_files',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('patch_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=False),
    sa.Column('change_type', sa.String(length=8), nullable=False),
    sa.Column('base_sha256', sa.String(length=64), nullable=True),
    sa.Column('new_sha256', sa.String(length=64), nullable=True),
    sa.Column('line_ending', sa.String(length=8), nullable=False),
    sa.Column('additions', sa.Integer(), nullable=False),
    sa.Column('deletions', sa.Integer(), nullable=False),
    sa.Column('diff', sa.Text(), nullable=False),
    sa.Column('new_content', sa.Text(), nullable=True),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('requirement_keys', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('unit_keys', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.CheckConstraint("change_type IN ('add', 'modify', 'delete')", name=op.f('ck_patch_files_change_type_valid')),
    sa.ForeignKeyConstraint(['patch_id'], ['proposed_patches.id'], name=op.f('fk_patch_files_patch_id_proposed_patches'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_patch_files')),
    sa.UniqueConstraint('patch_id', 'path', name='uq_patch_files_path')
    )
    op.create_table('patch_review_findings',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('patch_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('category', sa.String(length=32), nullable=False),
    sa.Column('severity', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('detail', sa.Text(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=True),
    sa.Column('line_start', sa.Integer(), nullable=True),
    sa.Column('line_end', sa.Integer(), nullable=True),
    sa.Column('side', sa.String(length=8), nullable=True),
    sa.Column('evidence', sa.Text(), nullable=False),
    sa.CheckConstraint("severity IN ('critical', 'high', 'medium', 'low', 'info')", name=op.f('ck_patch_review_findings_severity_valid')),
    sa.CheckConstraint("status IN ('confirmed', 'potential')", name=op.f('ck_patch_review_findings_status_valid')),
    sa.CheckConstraint('line_start IS NULL OR (line_start >= 1 AND line_end >= line_start AND path IS NOT NULL)', name=op.f('ck_patch_review_findings_line_range_valid')),
    sa.ForeignKeyConstraint(['patch_id'], ['proposed_patches.id'], name=op.f('fk_patch_review_findings_patch_id_proposed_patches'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_patch_review_findings')),
    sa.UniqueConstraint('patch_id', 'position', name='uq_patch_review_findings_position')
    )
    op.create_table('patch_validation_results',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('patch_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('summary', sa.Text(), nullable=False),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('executed_code', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('passed', 'failed', 'warning', 'skipped', 'blocked')", name=op.f('ck_patch_validation_results_status_valid')),
    sa.CheckConstraint('executed_code = false', name=op.f('ck_patch_validation_results_never_executed')),
    sa.ForeignKeyConstraint(['patch_id'], ['proposed_patches.id'], name=op.f('fk_patch_validation_results_patch_id_proposed_patches'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_patch_validation_results')),
    sa.UniqueConstraint('patch_id', 'kind', name='uq_patch_validation_results_kind')
    )


def downgrade() -> None:
    op.drop_table('patch_validation_results')
    op.drop_table('patch_review_findings')
    op.drop_table('patch_files')
    op.drop_index('ix_approval_records_task_decided', table_name='approval_records')
    op.drop_index(op.f('ix_approval_records_patch_id'), table_name='approval_records')
    op.drop_table('approval_records')
    op.drop_index('ix_task_requirements_task', table_name='task_requirements')
    op.drop_table('task_requirements')
    op.drop_index(op.f('ix_proposed_patches_plan_version_id'), table_name='proposed_patches')
    op.drop_table('proposed_patches')
    op.drop_table('implementation_steps')
    op.drop_table('task_plan_versions')
    op.drop_index('uq_engineering_jobs_active', table_name='engineering_jobs', postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.drop_index('ix_engineering_jobs_task_created', table_name='engineering_jobs')
    op.drop_index('ix_engineering_jobs_status_created', table_name='engineering_jobs')
    op.drop_table('engineering_jobs')
    op.drop_index('ix_engineering_task_events_task_id', table_name='engineering_task_events')
    op.drop_table('engineering_task_events')
    op.drop_index('ix_engineering_tasks_project_created', table_name='engineering_tasks')
    op.drop_table('engineering_tasks')
