"""Datasets, immutable dataset versions, and canonical cases ORM models (M2-05, D-012, D-022)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opentrace_server.db.base import Base, created_at, updated_at, uuid_pk
from opentrace_server.db.models.projects import project_ref

DATASET_SOURCE_FORMATS = ("jsonl", "csv", "api")


class Dataset(Base):
    """Named evaluation dataset container scoped to a project."""

    __tablename__ = "datasets"
    __table_args__ = (
        project_ref("datasets"),
        UniqueConstraint("project_id", "id"),
        UniqueConstraint("project_id", "slug"),
        Index("ix_datasets_project_created", "project_id", text("created_at DESC"), text("id DESC")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class DatasetVersion(Base):
    """Immutable imported snapshot of canonical cases with provenance, slices summary, and idempotency."""

    __tablename__ = "dataset_versions"
    __table_args__ = (
        project_ref("dataset_versions"),
        ForeignKeyConstraint(
            ["project_id", "dataset_id"],
            ["datasets.project_id", "datasets.id"],
            name="fk_dataset_versions_project_dataset",
            ondelete="CASCADE",
        ),
        UniqueConstraint("dataset_id", "version_number"),
        UniqueConstraint("project_id", "id"),
        Index(
            "uq_dataset_versions_idempotency",
            "dataset_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_dataset_versions_dataset_version", "dataset_id", text("version_number DESC")),
        CheckConstraint("version_number >= 1", name="version_number"),
        CheckConstraint("case_count >= 1", name="case_count"),
        CheckConstraint(f"source_format IN {DATASET_SOURCE_FORMATS}", name="source_format"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    dataset_id: Mapped[uuid.UUID] = mapped_column()
    version_number: Mapped[int] = mapped_column(Integer)
    case_count: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(Text)
    source_format: Mapped[str] = mapped_column(Text)
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    slice_summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    request_hash: Mapped[str | None] = mapped_column(Text)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at()


class DatasetCase(Base):
    """Immutable canonical case row belonging to one immutable DatasetVersion."""

    __tablename__ = "dataset_cases"
    __table_args__ = (
        project_ref("dataset_cases"),
        ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            name="fk_dataset_cases_project_version",
            ondelete="CASCADE",
        ),
        UniqueConstraint("dataset_version_id", "position"),
        UniqueConstraint("dataset_version_id", "case_key"),
        Index("ix_dataset_cases_version_pos", "dataset_version_id", "position", "id"),
        CheckConstraint("position >= 0", name="position"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    dataset_version_id: Mapped[uuid.UUID] = mapped_column()
    position: Mapped[int] = mapped_column(Integer)
    case_key: Mapped[str] = mapped_column(Text)
    case_hash: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text, server_default=text("'en'"))
    category: Mapped[str] = mapped_column(Text, server_default=text("'general'"))
    tags_json: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    case_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at()
