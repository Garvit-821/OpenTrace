"""ORM models. Import this package to register every table on Base.metadata."""

from opentrace_server.db.models.datasets import Dataset, DatasetCase, DatasetVersion
from opentrace_server.db.models.evaluations import EvalDataset, EvalModel, EvalRun
from opentrace_server.db.models.identity import ApiKey, AuditEvent, User, UserSession, Workspace, WorkspaceMember
from opentrace_server.db.models.projects import Artifact, OutboxEvent, Project, ProjectDeletion
from opentrace_server.db.models.registry import Model, ModelVersion

__all__ = [
    "ApiKey",
    "Artifact",
    "AuditEvent",
    "Dataset",
    "DatasetCase",
    "DatasetVersion",
    "EvalDataset",
    "EvalModel",
    "EvalRun",
    "Model",
    "ModelVersion",
    "OutboxEvent",
    "Project",
    "ProjectDeletion",
    "User",
    "UserSession",
    "Workspace",
    "WorkspaceMember",
]
