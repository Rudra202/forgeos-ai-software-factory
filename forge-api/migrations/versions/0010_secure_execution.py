"""Secure execution and patch application: working copies, applications, rollbacks, jobs, logs, policies (Phase 7).

Additive only: nine new tables, no change to existing tables or rows. Working copies are overlays (only changed files
are stored); snapshots are never modified. Network access and dependency installation are constrained off; only
``test`` jobs could ever record executed code. Downgrade drops exactly these tables.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0010'
down_revision: str | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('execution_environments',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('available', sa.Boolean(), nullable=False),
    sa.Column('validated', sa.Boolean(), nullable=False),
    sa.Column('capabilities', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('detected_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_execution_environments'))
    )
    op.create_index(op.f('ix_execution_environments_detected_at'), 'execution_environments', ['detected_at'], unique=False)
    op.create_table('execution_policies',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('policy', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('network', sa.String(length=16), server_default='none', nullable=False),
    sa.Column('dependency_install', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('updated_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("network = 'none'", name=op.f('ck_execution_policies_network_disabled')),
    sa.CheckConstraint('dependency_install = false', name=op.f('ck_execution_policies_dependency_install_disabled')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_execution_policies_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_execution_policies_updated_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_execution_policies')),
    sa.UniqueConstraint('project_id', name='uq_execution_policies_project')
    )
    op.create_table('working_copies',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('discarded_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('active', 'discarded')", name=op.f('ck_working_copies_status_valid')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_working_copies_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_working_copies_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['repository_snapshots.id'], name=op.f('fk_working_copies_snapshot_id_repository_snapshots'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_working_copies_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_working_copies'))
    )
    op.create_index('ix_working_copies_project_created', 'working_copies', ['project_id', 'created_at'], unique=False)
    op.create_index('uq_working_copies_active_task', 'working_copies', ['task_id'], unique=True, postgresql_where=sa.text("status = 'active'"))
    op.create_table('patch_applications',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('working_copy_id', sa.Uuid(), nullable=False),
    sa.Column('patch_id', sa.Uuid(), nullable=False),
    sa.Column('approval_id', sa.Uuid(), nullable=False),
    sa.Column('plan_version', sa.Integer(), nullable=False),
    sa.Column('patch_version', sa.Integer(), nullable=False),
    sa.Column('patch_digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('problems', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('checks', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('client_request_id', sa.Uuid(), nullable=True),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rolled_back_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('queued', 'applied', 'failed', 'rolled_back', 'cancelled')", name=op.f('ck_patch_applications_status_valid')),
    sa.ForeignKeyConstraint(['approval_id'], ['approval_records.id'], name=op.f('fk_patch_applications_approval_id_approval_records'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['patch_id'], ['proposed_patches.id'], name=op.f('fk_patch_applications_patch_id_proposed_patches'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_patch_applications_requested_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_patch_applications_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['working_copy_id'], ['working_copies.id'], name=op.f('fk_patch_applications_working_copy_id_working_copies'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_patch_applications')),
    sa.UniqueConstraint('task_id', 'client_request_id', name='uq_patch_applications_client_request')
    )
    op.create_index(op.f('ix_patch_applications_patch_id'), 'patch_applications', ['patch_id'], unique=False)
    op.create_index('ix_patch_applications_task_created', 'patch_applications', ['task_id', 'created_at'], unique=False)
    op.create_index('uq_patch_applications_applied', 'patch_applications', ['working_copy_id'], unique=True, postgresql_where=sa.text("status = 'applied'"))
    op.create_table('applied_files',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('application_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=False),
    sa.Column('change_type', sa.String(length=8), nullable=False),
    sa.Column('before_sha256', sa.String(length=64), nullable=True),
    sa.Column('before_source', sa.String(length=16), nullable=False),
    sa.Column('after_sha256', sa.String(length=64), nullable=True),
    sa.CheckConstraint("before_source IN ('snapshot', 'overlay', 'absent')", name=op.f('ck_applied_files_before_source_valid')),
    sa.CheckConstraint("change_type IN ('add', 'modify', 'delete')", name=op.f('ck_applied_files_change_type_valid')),
    sa.ForeignKeyConstraint(['application_id'], ['patch_applications.id'], name=op.f('fk_applied_files_application_id_patch_applications'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_applied_files')),
    sa.UniqueConstraint('application_id', 'path', name='uq_applied_files_path')
    )
    op.create_table('rollback_records',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('application_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('problems', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('queued', 'completed', 'refused', 'failed', 'cancelled')", name=op.f('ck_rollback_records_status_valid')),
    sa.ForeignKeyConstraint(['application_id'], ['patch_applications.id'], name=op.f('fk_rollback_records_application_id_patch_applications'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_rollback_records_requested_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rollback_records'))
    )
    op.create_index(op.f('ix_rollback_records_application_id'), 'rollback_records', ['application_id'], unique=False)
    op.create_table('working_copy_files',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('working_copy_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=False),
    sa.Column('content', sa.Text(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('application_id', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('(content IS NULL) = (sha256 IS NULL)', name=op.f('ck_working_copy_files_content_hash_consistent')),
    sa.ForeignKeyConstraint(['application_id'], ['patch_applications.id'], name=op.f('fk_working_copy_files_application_id_patch_applications'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['working_copy_id'], ['working_copies.id'], name=op.f('fk_working_copy_files_working_copy_id_working_copies'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_working_copy_files')),
    sa.UniqueConstraint('working_copy_id', 'path', name='uq_working_copy_files_path')
    )
    op.create_table('execution_jobs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('working_copy_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('application_id', sa.Uuid(), nullable=True),
    sa.Column('rollback_id', sa.Uuid(), nullable=True),
    sa.Column('policy', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('command_key', sa.String(length=32), nullable=True),
    sa.Column('timeout_s', sa.Integer(), nullable=False),
    sa.Column('cancel_requested', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('executed_code', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('exit_code', sa.Integer(), nullable=True),
    sa.Column('resource_usage', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('log_bytes', sa.Integer(), server_default='0', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('client_request_id', sa.Uuid(), nullable=True),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("executed_code = false OR kind = 'test'", name=op.f('ck_execution_jobs_only_tests_execute')),
    sa.CheckConstraint("kind IN ('apply', 'rollback', 'test')", name=op.f('ck_execution_jobs_kind_valid')),
    sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'timed_out', 'interrupted', 'blocked')", name=op.f('ck_execution_jobs_status_valid')),
    sa.ForeignKeyConstraint(['application_id'], ['patch_applications.id'], name=op.f('fk_execution_jobs_application_id_patch_applications'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_execution_jobs_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_execution_jobs_requested_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['rollback_id'], ['rollback_records.id'], name=op.f('fk_execution_jobs_rollback_id_rollback_records'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['engineering_tasks.id'], name=op.f('fk_execution_jobs_task_id_engineering_tasks'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['working_copy_id'], ['working_copies.id'], name=op.f('fk_execution_jobs_working_copy_id_working_copies'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_execution_jobs_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_execution_jobs')),
    sa.UniqueConstraint('task_id', 'client_request_id', name='uq_execution_jobs_client_request')
    )
    op.create_index('ix_execution_jobs_status_created', 'execution_jobs', ['status', 'created_at'], unique=False)
    op.create_index('ix_execution_jobs_task_created', 'execution_jobs', ['task_id', 'created_at'], unique=False)
    op.create_index('ix_execution_jobs_workspace_status', 'execution_jobs', ['workspace_id', 'status'], unique=False)
    op.create_index('uq_execution_jobs_active_copy', 'execution_jobs', ['working_copy_id'], unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.create_table('execution_logs',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('job_id', sa.Uuid(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('stream', sa.String(length=8), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("stream IN ('system', 'stdout', 'stderr')", name=op.f('ck_execution_logs_stream_valid')),
    sa.ForeignKeyConstraint(['job_id'], ['execution_jobs.id'], name=op.f('fk_execution_logs_job_id_execution_jobs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_execution_logs')),
    sa.UniqueConstraint('job_id', 'seq', name='uq_execution_logs_seq')
    )


def downgrade() -> None:
    op.drop_table('execution_logs')
    op.drop_index('uq_execution_jobs_active_copy', table_name='execution_jobs', postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.drop_index('ix_execution_jobs_workspace_status', table_name='execution_jobs')
    op.drop_index('ix_execution_jobs_task_created', table_name='execution_jobs')
    op.drop_index('ix_execution_jobs_status_created', table_name='execution_jobs')
    op.drop_table('execution_jobs')
    op.drop_table('working_copy_files')
    op.drop_index(op.f('ix_rollback_records_application_id'), table_name='rollback_records')
    op.drop_table('rollback_records')
    op.drop_table('applied_files')
    op.drop_index('uq_patch_applications_applied', table_name='patch_applications', postgresql_where=sa.text("status = 'applied'"))
    op.drop_index('ix_patch_applications_task_created', table_name='patch_applications')
    op.drop_index(op.f('ix_patch_applications_patch_id'), table_name='patch_applications')
    op.drop_table('patch_applications')
    op.drop_index('uq_working_copies_active_task', table_name='working_copies', postgresql_where=sa.text("status = 'active'"))
    op.drop_index('ix_working_copies_project_created', table_name='working_copies')
    op.drop_table('working_copies')
    op.drop_table('execution_policies')
    op.drop_index(op.f('ix_execution_environments_detected_at'), table_name='execution_environments')
    op.drop_table('execution_environments')
