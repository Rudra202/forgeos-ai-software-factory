"""SQLAlchemy ORM models. Import from here so Alembic sees every table."""

from app.models.appbuilder import AppBuildEvent, AppPreview, AppVersion
from app.models.audit import AuditLog
from app.models.base import Base
from app.models.engineering import (
    ApprovalRecord,
    EngineeringJob,
    EngineeringTask,
    EngineeringTaskEvent,
    ImplementationStep,
    PatchFile,
    PatchReviewFinding,
    PatchValidationResult,
    ProposedPatch,
    TaskPlanVersion,
    TaskRequirement,
)
from app.models.execution import (
    AppliedFile,
    ExecutionEnvironment,
    ExecutionJob,
    ExecutionLog,
    ExecutionPolicyRow,
    PatchApplication,
    RollbackRecord,
    WorkingCopy,
    WorkingCopyFile,
)
from app.models.github import (
    GitHubConnection,
    GitHubInstallationToken,
    GitHubOAuthState,
    GitHubWebhookDelivery,
    ProjectRepository,
    RepositorySnapshot,
    SnapshotDirectory,
    SnapshotFile,
)
from app.models.identity import User, UserSession
from app.models.intelligence import AnalysisEvidence, AnalysisFinding, RepositoryAnalysis
from app.models.runs import TERMINAL_RUN_STATUSES, Approval, RunEvent, StepRun, WorkflowRun
from app.models.tenancy import ROLE_RANK, Project, Workspace, WorkspaceMember

__all__ = [
    "AppBuildEvent",
    "AppPreview",
    "AppVersion",
    "AppliedFile",
    "ExecutionEnvironment",
    "ExecutionJob",
    "ExecutionLog",
    "ExecutionPolicyRow",
    "PatchApplication",
    "RollbackRecord",
    "WorkingCopy",
    "WorkingCopyFile",
    "ApprovalRecord",
    "EngineeringJob",
    "EngineeringTask",
    "EngineeringTaskEvent",
    "ImplementationStep",
    "PatchFile",
    "PatchReviewFinding",
    "PatchValidationResult",
    "ProposedPatch",
    "TaskPlanVersion",
    "TaskRequirement",
    "AnalysisEvidence",
    "AnalysisFinding",
    "RepositoryAnalysis",
    "ROLE_RANK",
    "TERMINAL_RUN_STATUSES",
    "Approval",
    "AuditLog",
    "Base",
    "GitHubConnection",
    "GitHubInstallationToken",
    "GitHubOAuthState",
    "GitHubWebhookDelivery",
    "ProjectRepository",
    "RepositorySnapshot",
    "SnapshotDirectory",
    "SnapshotFile",
    "Project",
    "RunEvent",
    "StepRun",
    "User",
    "UserSession",
    "WorkflowRun",
    "Workspace",
    "WorkspaceMember",
]
