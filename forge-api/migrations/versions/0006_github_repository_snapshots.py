"""GitHub connections, project repositories and repository snapshots (Phase 4).

Additive only: six new tables, no change to existing tables or rows. Downgrade drops exactly these
tables (and their data). Installation tokens are stored only as AES-256-GCM ciphertext; OAuth states
only as SHA-256 hashes.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0006'
down_revision: str | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('github_connections',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('installation_id', sa.BigInteger(), nullable=False),
    sa.Column('account_login', sa.String(length=100), nullable=False),
    sa.Column('account_type', sa.String(length=32), nullable=False),
    sa.Column('account_id', sa.BigInteger(), nullable=False),
    sa.Column('repository_selection', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('simulated', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('active', 'revoked')", name=op.f('ck_github_connections_status_valid')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_github_connections_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_github_connections_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_github_connections')),
    sa.UniqueConstraint('workspace_id', 'installation_id', name='uq_github_connections_workspace_installation')
    )
    op.create_index(op.f('ix_github_connections_installation_id'), 'github_connections', ['installation_id'], unique=False)
    op.create_index(op.f('ix_github_connections_workspace_id'), 'github_connections', ['workspace_id'], unique=False)
    op.create_table('github_oauth_states',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('state_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_github_oauth_states_user_id_users'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_github_oauth_states_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_github_oauth_states')),
    sa.UniqueConstraint('state_hash', name=op.f('uq_github_oauth_states_state_hash'))
    )
    op.create_index(op.f('ix_github_oauth_states_user_id'), 'github_oauth_states', ['user_id'], unique=False)
    op.create_index(op.f('ix_github_oauth_states_workspace_id'), 'github_oauth_states', ['workspace_id'], unique=False)
    op.create_table('github_installation_tokens',
    sa.Column('connection_id', sa.Uuid(), nullable=False),
    sa.Column('ciphertext', sa.Text(), nullable=False),
    sa.Column('key_id', sa.String(length=32), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['connection_id'], ['github_connections.id'], name=op.f('fk_github_installation_tokens_connection_id_github_connections'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('connection_id', name=op.f('pk_github_installation_tokens'))
    )
    op.create_table('project_repositories',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('connection_id', sa.Uuid(), nullable=True),
    sa.Column('github_repository_id', sa.BigInteger(), nullable=False),
    sa.Column('owner', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('default_branch', sa.String(length=255), nullable=False),
    sa.Column('private', sa.Boolean(), nullable=False),
    sa.Column('html_url', sa.String(length=500), nullable=False),
    sa.Column('simulated', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('linked_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['connection_id'], ['github_connections.id'], name=op.f('fk_project_repositories_connection_id_github_connections'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['linked_by'], ['users.id'], name=op.f('fk_project_repositories_linked_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_project_repositories_project_id_projects'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_project_repositories')),
    sa.UniqueConstraint('project_id', name=op.f('uq_project_repositories_project_id'))
    )
    op.create_index(op.f('ix_project_repositories_connection_id'), 'project_repositories', ['connection_id'], unique=False)
    op.create_table('repository_snapshots',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_repository_id', sa.Uuid(), nullable=False),
    sa.Column('branch', sa.String(length=255), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('file_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('stored_bytes', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('archive_bytes', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('skipped', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
    sa.Column('simulated', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("commit_sha ~ '^[0-9a-f]{40}$'", name=op.f('ck_repository_snapshots_commit_sha_valid')),
    sa.CheckConstraint("status IN ('queued', 'ingesting', 'completed', 'failed')", name=op.f('ck_repository_snapshots_status_valid')),
    sa.ForeignKeyConstraint(['project_repository_id'], ['project_repositories.id'], name=op.f('fk_repository_snapshots_project_repository_id_project_repositories'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_repository_snapshots_requested_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_repository_snapshots')),
    sa.UniqueConstraint('project_repository_id', 'commit_sha', name='uq_repository_snapshots_repo_commit')
    )
    op.create_index(op.f('ix_repository_snapshots_project_repository_id'), 'repository_snapshots', ['project_repository_id'], unique=False)
    op.create_index('ix_repository_snapshots_repo_created_at', 'repository_snapshots', ['project_repository_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_repository_snapshots_status'), 'repository_snapshots', ['status'], unique=False)
    op.create_table('snapshot_files',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=False),
    sa.Column('size', sa.BigInteger(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('content_status', sa.String(length=16), nullable=False),
    sa.Column('content', sa.Text(), nullable=True),
    sa.CheckConstraint("content_status IN ('stored', 'binary', 'too_large')", name=op.f('ck_snapshot_files_content_status_valid')),
    sa.ForeignKeyConstraint(['snapshot_id'], ['repository_snapshots.id'], name=op.f('fk_snapshot_files_snapshot_id_repository_snapshots'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_snapshot_files')),
    sa.UniqueConstraint('snapshot_id', 'path', name='uq_snapshot_files_snapshot_path')
    )


def downgrade() -> None:
    op.drop_table('snapshot_files')
    op.drop_index(op.f('ix_repository_snapshots_status'), table_name='repository_snapshots')
    op.drop_index('ix_repository_snapshots_repo_created_at', table_name='repository_snapshots')
    op.drop_index(op.f('ix_repository_snapshots_project_repository_id'), table_name='repository_snapshots')
    op.drop_table('repository_snapshots')
    op.drop_index(op.f('ix_project_repositories_connection_id'), table_name='project_repositories')
    op.drop_table('project_repositories')
    op.drop_table('github_installation_tokens')
    op.drop_index(op.f('ix_github_oauth_states_workspace_id'), table_name='github_oauth_states')
    op.drop_index(op.f('ix_github_oauth_states_user_id'), table_name='github_oauth_states')
    op.drop_table('github_oauth_states')
    op.drop_index(op.f('ix_github_connections_workspace_id'), table_name='github_connections')
    op.drop_index(op.f('ix_github_connections_installation_id'), table_name='github_connections')
    op.drop_table('github_connections')
