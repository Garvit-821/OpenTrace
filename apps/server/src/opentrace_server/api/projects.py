"""Project management and settings endpoints (PRD §8.2, D-011, D-012)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from opentrace_core.schemas.common import Page
from opentrace_server.api.auth import NO_NUL
from opentrace_server.api.deps import Principal, client_ip, get_db, require_scope
from opentrace_server.api.pagination import DEFAULT_LIMIT, Limit
from opentrace_server.db.models import Project
from opentrace_server.errors import ApiError
from opentrace_server.services import audit, projects

router = APIRouter(tags=["projects"])
Db = Annotated[Session, Depends(get_db)]
Reader = Annotated[Principal, Depends(require_scope("read"))]
Writer = Annotated[Principal, Depends(require_scope("write"))]

SLUG = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ViolationMode = Literal["drop", "reject"]
_NON_NULLABLE_PATCH_FIELDS = frozenset(
    {"name", "content_capture_enabled", "content_capture_violation", "remote_judges_allowed", "min_slice_sample_count"}
)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=NO_NUL)
    slug: str | None = SLUG
    description: str | None = Field(default=None, max_length=2000, pattern=NO_NUL)
    content_capture_enabled: bool | None = Field(
        default=None, description="admin only; defaults to OPENTRACE_CONTENT_CAPTURE_DEFAULT"
    )
    content_capture_violation: ViolationMode = "drop"
    remote_judges_allowed: bool | None = Field(default=None, description="admin only; defaults to false")
    min_slice_sample_count: int = Field(default=30, ge=1, le=100_000)
    observation_retention_days: int | None = Field(default=None, ge=1, le=36_500)
    content_retention_days: int | None = Field(default=None, ge=1, le=36_500)
    evaluation_output_retention_days: int | None = Field(default=None, ge=1, le=36_500)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must not be blank")
        return value


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120, pattern=NO_NUL)
    description: str | None = Field(default=None, max_length=2000, pattern=NO_NUL)
    content_capture_enabled: bool | None = None
    content_capture_violation: ViolationMode | None = None
    remote_judges_allowed: bool | None = None
    min_slice_sample_count: int | None = Field(default=None, ge=1, le=100_000)
    observation_retention_days: int | None = Field(default=None, ge=1, le=36_500)
    content_retention_days: int | None = Field(default=None, ge=1, le=36_500)
    evaluation_output_retention_days: int | None = Field(default=None, ge=1, le=36_500)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("name must not be blank")
        return value


class ProjectOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    description: str | None
    content_capture_enabled: bool
    content_capture_violation: ViolationMode
    remote_judges_allowed: bool
    min_slice_sample_count: int
    observation_retention_days: int | None
    content_retention_days: int | None
    evaluation_output_retention_days: int | None
    created_at: datetime
    updated_at: datetime


def _out(project: Project) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        workspace_id=project.workspace_id,
        name=project.name,
        slug=project.slug,
        description=project.description,
        content_capture_enabled=project.content_capture_enabled,
        content_capture_violation=cast(ViolationMode, project.content_capture_violation),
        remote_judges_allowed=project.remote_judges_allowed,
        min_slice_sample_count=project.min_slice_sample_count,
        observation_retention_days=project.observation_retention_days,
        content_retention_days=project.content_retention_days,
        evaluation_output_retention_days=project.evaluation_output_retention_days,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _audit(
    db: Session, request: Request, actor: Principal, project: Project, action: str, meta: dict[str, object]
) -> None:
    audit.record(
        db,
        workspace_id=actor.workspace_id,
        action=action,
        actor_user_id=actor.user_id,
        actor_api_key_id=actor.api_key_id,
        project_id=project.id,
        resource_type="project",
        resource_id=project.id,
        metadata=meta,
        client_ip=client_ip(request),
    )


@router.get("/projects")
def list_projects(
    db: Db, principal: Reader, limit: Limit = DEFAULT_LIMIT, cursor: str | None = None
) -> Page[ProjectOut]:
    items, next_cursor = projects.list_projects(db, principal, limit=limit, cursor=cursor)
    return Page(items=[_out(p) for p in items], next_cursor=next_cursor)


@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate, request: Request, db: Db, principal: Writer) -> ProjectOut:
    default_capture = request.app.state.settings.content_capture_default
    project = projects.create(
        db,
        principal,
        name=body.name,
        slug=body.slug,
        description=body.description,
        content_capture_enabled=body.content_capture_enabled,
        default_content_capture=default_capture,
        content_capture_violation=body.content_capture_violation,
        remote_judges_allowed=body.remote_judges_allowed,
        min_slice_sample_count=body.min_slice_sample_count,
        observation_retention_days=body.observation_retention_days,
        content_retention_days=body.content_retention_days,
        evaluation_output_retention_days=body.evaluation_output_retention_days,
    )
    _audit(
        db,
        request,
        principal,
        project,
        "project.create",
        {
            "slug": project.slug,
            "content_capture_enabled": project.content_capture_enabled,
            "remote_judges_allowed": project.remote_judges_allowed,
        },
    )
    return _out(project)


@router.get("/projects/{project_id}")
def get_project(project_id: uuid.UUID, db: Db, principal: Reader) -> ProjectOut:
    return _out(projects.get(db, principal, project_id))


@router.patch("/projects/{project_id}")
def update_project(
    project_id: uuid.UUID, body: ProjectUpdate, request: Request, db: Db, principal: Writer
) -> ProjectOut:
    values = body.model_dump()
    for field in body.model_fields_set & _NON_NULLABLE_PATCH_FIELDS:
        if values[field] is None:
            raise ApiError(422, "validation_error", f"{field} cannot be null.")
    project, audits = projects.update(db, principal, project_id, fields_set=set(body.model_fields_set), values=values)
    for action, meta in audits:
        _audit(db, request, principal, project, action, meta)
    return _out(project)
