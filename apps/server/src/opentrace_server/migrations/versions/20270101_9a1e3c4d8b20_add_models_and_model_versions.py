"""add models and model_versions tables

Revision ID: 9a1e3c4d8b20
Revises: 7c41e9a2b810
Create Date: 2027-01-01 13:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9a1e3c4d8b20"
down_revision: str | None = "7c41e9a2b810"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDER_TYPES = "('ollama', 'openai_compatible', 'transformers', 'fake')"
_ENDPOINT_SCOPES = "('local', 'remote')"


def upgrade() -> None:
    op.create_table(
        "models",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("provider_type", sa.Text(), nullable=False),
        sa.Column("model_identifier", sa.Text(), nullable=False),
        sa.Column("endpoint_url", sa.Text(), nullable=True),
        sa.Column("endpoint_scope", sa.Text(), server_default=sa.text("'local'"), nullable=False),
        sa.Column("secret_ref", sa.Text(), nullable=True),
        sa.Column(
            "capabilities_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "default_parameters_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(f"provider_type IN {_PROVIDER_TYPES}", name=op.f("ck_models_provider_type")),
        sa.CheckConstraint(f"endpoint_scope IN {_ENDPOINT_SCOPES}", name=op.f("ck_models_endpoint_scope")),
        sa.CheckConstraint(
            "secret_ref IS NULL OR secret_ref LIKE 'env:%' OR secret_ref LIKE 'file:%'",
            name=op.f("ck_models_secret_ref"),
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name=op.f("fk_models_created_by_user_id_users"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_models_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_models_workspace_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_models")),
        sa.UniqueConstraint("project_id", "id", name=op.f("uq_models_project_id_id")),
    )
    op.create_index(
        "ix_models_project_created",
        "models",
        ["project_id", sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
    )

    op.create_table(
        "model_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("model_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("provider_type", sa.Text(), nullable=False),
        sa.Column("model_identifier", sa.Text(), nullable=False),
        sa.Column("resolved_revision", sa.Text(), nullable=True),
        sa.Column("revision_pinned", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("endpoint_url", sa.Text(), nullable=True),
        sa.Column("endpoint_scope", sa.Text(), server_default=sa.text("'local'"), nullable=False),
        sa.Column("secret_ref_set", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "capabilities_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "parameters_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("config_hash", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("version_number >= 1", name=op.f("ck_model_versions_version_number")),
        sa.CheckConstraint(f"provider_type IN {_PROVIDER_TYPES}", name=op.f("ck_model_versions_provider_type")),
        sa.CheckConstraint(f"endpoint_scope IN {_ENDPOINT_SCOPES}", name=op.f("ck_model_versions_endpoint_scope")),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_model_versions_created_by_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "model_id"],
            ["models.project_id", "models.id"],
            name="fk_model_versions_project_model",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name=op.f("fk_model_versions_workspace_id_workspaces"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_model_versions_workspace_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_versions")),
        sa.UniqueConstraint("model_id", "version_number", name=op.f("uq_model_versions_model_id_version_number")),
        sa.UniqueConstraint("project_id", "id", name=op.f("uq_model_versions_project_id_id")),
    )
    op.create_index(
        "ix_model_versions_model_version",
        "model_versions",
        ["model_id", sa.literal_column("version_number DESC")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_model_versions_model_version", table_name="model_versions")
    op.drop_table("model_versions")
    op.drop_index("ix_models_project_created", table_name="models")
    op.drop_table("models")
