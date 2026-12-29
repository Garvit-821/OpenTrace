"""Persisted local model targets, evaluation datasets, and immutable runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opentrace_server.db.base import Base, created_at, uuid_pk
from opentrace_server.db.models.projects import project_ref

EVAL_PROVIDER_TYPES = ("fake", "ollama", "openai_compatible")
EVAL_RUN_STATUSES = ("completed", "failed")


class EvalModel(Base):
    __tablename__ = "eval_models"
    __table_args__ = (
        project_ref("eval_models"),
        UniqueConstraint("project_id", "id"),
        CheckConstraint(f"provider_type IN {EVAL_PROVIDER_TYPES}", name="provider_type"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    provider_type: Mapped[str] = mapped_column(Text)
    model_identifier: Mapped[str] = mapped_column(Text)
    endpoint_url: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = created_at()


class EvalDataset(Base):
    __tablename__ = "eval_datasets"
    __table_args__ = (
        project_ref("eval_datasets"),
        UniqueConstraint("project_id", "slug"),
        UniqueConstraint("project_id", "id"),
        CheckConstraint("case_count >= 1", name="case_count"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    cases_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    case_count: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = (
        project_ref("eval_runs"),
        UniqueConstraint("project_id", "id"),
        CheckConstraint(f"status IN {EVAL_RUN_STATUSES}", name="status"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("eval_datasets.id", ondelete="SET NULL"))
    dataset_name: Mapped[str] = mapped_column(Text)
    model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("eval_models.id", ondelete="SET NULL"))
    provider_type: Mapped[str] = mapped_column(Text)
    model_identifier: Mapped[str] = mapped_column(Text)
    evaluators_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(Text)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    results_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
