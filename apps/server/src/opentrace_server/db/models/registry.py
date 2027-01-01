"""Model registry and immutable model version ORM models (docs/architecture.md §4.3, D-009, D-012)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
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

MODEL_PROVIDER_TYPES = ("ollama", "openai_compatible", "transformers", "fake")
ENDPOINT_SCOPES = ("local", "remote")


class Model(Base):
    """Mutable registered model definition scoped to a project. Execution always targets a ModelVersion."""

    __tablename__ = "models"
    __table_args__ = (
        project_ref("models"),
        UniqueConstraint("project_id", "id"),
        CheckConstraint(f"provider_type IN {MODEL_PROVIDER_TYPES}", name="provider_type"),
        CheckConstraint(f"endpoint_scope IN {ENDPOINT_SCOPES}", name="endpoint_scope"),
        CheckConstraint(
            "secret_ref IS NULL OR secret_ref LIKE 'env:%' OR secret_ref LIKE 'file:%'",
            name="secret_ref",
        ),
        Index("ix_models_project_created", "project_id", text("created_at DESC"), text("id DESC")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    provider_type: Mapped[str] = mapped_column(Text)
    model_identifier: Mapped[str] = mapped_column(Text)
    endpoint_url: Mapped[str | None] = mapped_column(Text)
    endpoint_scope: Mapped[str] = mapped_column(Text, server_default=text("'local'"))
    secret_ref: Mapped[str | None] = mapped_column(Text)
    capabilities_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    default_parameters_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ModelVersion(Base):
    """Immutable snapshot of a model configuration, revision pinning, and capability declaration (D-009)."""

    __tablename__ = "model_versions"
    __table_args__ = (
        project_ref("model_versions"),
        ForeignKeyConstraint(
            ["project_id", "model_id"],
            ["models.project_id", "models.id"],
            name="fk_model_versions_project_model",
            ondelete="CASCADE",
        ),
        UniqueConstraint("model_id", "version_number"),
        UniqueConstraint("project_id", "id"),
        CheckConstraint("version_number >= 1", name="version_number"),
        CheckConstraint(f"provider_type IN {MODEL_PROVIDER_TYPES}", name="provider_type"),
        CheckConstraint(f"endpoint_scope IN {ENDPOINT_SCOPES}", name="endpoint_scope"),
        Index("ix_model_versions_model_version", "model_id", text("version_number DESC")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    model_id: Mapped[uuid.UUID] = mapped_column()
    version_number: Mapped[int] = mapped_column(Integer)
    provider_type: Mapped[str] = mapped_column(Text)
    model_identifier: Mapped[str] = mapped_column(Text)
    resolved_revision: Mapped[str | None] = mapped_column(Text)
    revision_pinned: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    endpoint_url: Mapped[str | None] = mapped_column(Text)
    endpoint_scope: Mapped[str] = mapped_column(Text, server_default=text("'local'"))
    secret_ref_set: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    capabilities_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    config_hash: Mapped[str] = mapped_column(Text)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at()
