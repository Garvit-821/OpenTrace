"""Projects, project deletions, artifacts and the transactional outbox (docs/architecture.md §4.2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opentrace_server.db.base import Base, created_at, updated_at, uuid_pk

ARTIFACT_KINDS = ("observation_content", "run_export", "dataset_export", "dataset_upload", "judge_evidence")
ASYNC_STATUSES = ("queued", "running", "completed", "failed")
OUTBOX_KINDS = ("run.execute", "evaluation.execute", "comparison.compute", "regression_check.compute", "project.delete")


def _positive_or_null(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IS NULL OR {column} > 0", name=column)


def project_ref(table: str) -> ForeignKeyConstraint:
    """Composite tenant reference: the project must belong to the same workspace (D-012)."""
    return ForeignKeyConstraint(
        ["workspace_id", "project_id"],
        ["projects.workspace_id", "projects.id"],
        name=f"fk_{table}_workspace_project",
        ondelete="CASCADE",
    )


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug"),
        UniqueConstraint("workspace_id", "id"),
        CheckConstraint("content_capture_violation IN ('drop', 'reject')", name="content_capture_violation"),
        CheckConstraint("min_slice_sample_count > 0", name="min_slice_sample_count"),
        _positive_or_null("observation_retention_days"),
        _positive_or_null("content_retention_days"),
        _positive_or_null("evaluation_output_retention_days"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    content_capture_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    content_capture_violation: Mapped[str] = mapped_column(Text, server_default=text("'drop'"))
    remote_judges_allowed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    min_slice_sample_count: Mapped[int] = mapped_column(Integer, server_default=text("30"))
    observation_retention_days: Mapped[int | None] = mapped_column(Integer)
    content_retention_days: Mapped[int | None] = mapped_column(Integer)
    evaluation_output_retention_days: Mapped[int | None] = mapped_column(Integer)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class LeaseColumns:
    """Lease and fencing columns carried by every asynchronous resource (D-010)."""

    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_generation: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProjectDeletion(LeaseColumns, Base):
    __tablename__ = "project_deletions"
    __table_args__ = (
        project_ref("project_deletions"),
        CheckConstraint(f"status IN {ASYNC_STATUSES}", name="status"),
        UniqueConstraint("project_id", "id"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    preview_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    error_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Artifact(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        project_ref("artifacts"),
        UniqueConstraint("project_id", "id"),
        CheckConstraint(f"kind IN {ARTIFACT_KINDS}", name="kind"),
        CheckConstraint("byte_size >= 0", name="byte_size"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(Text)
    storage_backend: Mapped[str] = mapped_column(Text, server_default=text("'local'"))
    storage_key: Mapped[str] = mapped_column(Text, unique=True)
    media_type: Mapped[str] = mapped_column(Text)
    byte_size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    sensitive: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_api_key_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("api_keys.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_events_pending", "available_at", postgresql_where=text("dispatched_at IS NULL")),
        # A mistyped kind would be stored and never dispatched; reject it at write time.
        CheckConstraint(f"kind IN {OUTBOX_KINDS}", name="kind"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[uuid.UUID] = mapped_column()
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = created_at()
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
