"""Model registry and immutable model version HTTP endpoints (M2-04, D-009, D-011)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator

from opentrace_server.api.auth import NO_NUL
from opentrace_server.api.deps import Db, Principal, client_ip, require_scope
from opentrace_server.api.pagination import DEFAULT_LIMIT, Limit
from opentrace_server.db.models import Model, ModelVersion
from opentrace_server.services import models as model_svc
from opentrace_server.services.models import EndpointScope, ProviderType
from opentrace_server.settings import Settings

router = APIRouter(tags=["models"])
Reader = Annotated[Principal, Depends(require_scope("read"))]
Writer = Annotated[Principal, Depends(require_scope("write"))]


def _settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


class ModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=NO_NUL)
    provider_type: ProviderType
    model_identifier: str = Field(min_length=1, max_length=256, pattern=NO_NUL)
    endpoint_url: str | None = Field(default=None, max_length=512, pattern=NO_NUL)
    endpoint_scope: EndpointScope = "local"
    secret_ref: str | None = Field(default=None, max_length=520, pattern=NO_NUL)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    default_parameters: dict[str, Any] = Field(default_factory=dict)
    resolved_revision: str | None = Field(default=None, max_length=256, pattern=NO_NUL)

    @field_validator("name", "model_identifier")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped


class ModelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120, pattern=NO_NUL)
    model_identifier: str | None = Field(default=None, min_length=1, max_length=256, pattern=NO_NUL)
    endpoint_url: str | None = Field(default=None, max_length=512, pattern=NO_NUL)
    endpoint_scope: EndpointScope | None = None
    secret_ref: str | None = Field(default=None, max_length=520, pattern=NO_NUL)
    capabilities: dict[str, Any] | None = None
    default_parameters: dict[str, Any] | None = None
    resolved_revision: str | None = Field(default=None, max_length=256, pattern=NO_NUL)

    @field_validator("name", "model_identifier")
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped


class ModelVersionCreate(BaseModel):
    resolved_revision: str | None = Field(default=None, max_length=256, pattern=NO_NUL)
    endpoint_url: str | None = Field(default=None, max_length=512, pattern=NO_NUL)
    capabilities: dict[str, Any] | None = None
    parameters: dict[str, Any] | None = None


class ModelVersionOut(BaseModel):
    """Immutable model configuration snapshot. Never exposes `secret_ref` (D-009)."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    model_id: uuid.UUID
    version_number: int
    provider_type: ProviderType
    model_identifier: str
    resolved_revision: str | None
    revision_pinned: bool
    endpoint_url: str | None
    endpoint_scope: EndpointScope
    secret_ref_set: bool
    capabilities: dict[str, Any]
    parameters: dict[str, Any]
    config_hash: str
    created_at: datetime


class ModelOut(BaseModel):
    """Registered model view. Exposes `secret_ref_set` boolean only (D-009)."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    provider_type: ProviderType
    model_identifier: str
    endpoint_url: str | None
    endpoint_scope: EndpointScope
    secret_ref_set: bool
    capabilities: dict[str, Any]
    default_parameters: dict[str, Any]
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    latest_version: ModelVersionOut | None = None


class ModelListOut(BaseModel):
    items: list[ModelOut]
    next_cursor: str | None = None


class ModelVersionListOut(BaseModel):
    items: list[ModelVersionOut]
    next_cursor: str | None = None


class ModelConnectionTestOut(BaseModel):
    healthy: bool
    detail: str
    latency_ms: float | None = None
    resolved_revision: str | None = None
    revision_pinned: bool
    capabilities: dict[str, Any]


def _version_out(row: ModelVersion) -> ModelVersionOut:
    return ModelVersionOut(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        model_id=row.model_id,
        version_number=row.version_number,
        provider_type=cast(ProviderType, row.provider_type),
        model_identifier=row.model_identifier,
        resolved_revision=row.resolved_revision,
        revision_pinned=row.revision_pinned,
        endpoint_url=row.endpoint_url,
        endpoint_scope=cast(EndpointScope, row.endpoint_scope),
        secret_ref_set=row.secret_ref_set,
        capabilities=row.capabilities_json,
        parameters=row.parameters_json,
        config_hash=row.config_hash,
        created_at=row.created_at,
    )


def _model_out(row: Model, latest: ModelVersion | None) -> ModelOut:
    return ModelOut(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        name=row.name,
        provider_type=cast(ProviderType, row.provider_type),
        model_identifier=row.model_identifier,
        endpoint_url=row.endpoint_url,
        endpoint_scope=cast(EndpointScope, row.endpoint_scope),
        secret_ref_set=row.secret_ref is not None,
        capabilities=row.capabilities_json,
        default_parameters=row.default_parameters_json,
        archived_at=row.archived_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        latest_version=_version_out(latest) if latest is not None else None,
    )


@router.post("/projects/{project_id}/models", response_model=ModelOut, status_code=201)
def create_model(project_id: uuid.UUID, body: ModelCreate, request: Request, db: Db, actor: Writer) -> ModelOut:
    row, version = model_svc.create_model(
        db,
        actor,
        project_id,
        _settings(request),
        name=body.name,
        provider_type=body.provider_type,
        model_identifier=body.model_identifier,
        endpoint_url=body.endpoint_url,
        endpoint_scope=body.endpoint_scope,
        secret_ref=body.secret_ref,
        capabilities=body.capabilities,
        default_parameters=body.default_parameters,
        resolved_revision=body.resolved_revision,
        request_ip=client_ip(request),
    )
    return _model_out(row, version)


@router.get("/projects/{project_id}/models", response_model=ModelListOut)
def list_models(
    project_id: uuid.UUID,
    db: Db,
    actor: Reader,
    include_archived: Annotated[bool, Query()] = False,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> ModelListOut:
    rows, next_cursor = model_svc.list_models(
        db, actor, project_id, include_archived=include_archived, limit=limit, cursor=cursor
    )
    return ModelListOut(items=[_model_out(row, ver) for row, ver in rows], next_cursor=next_cursor)


@router.get("/models/{model_id}", response_model=ModelOut)
def get_model(model_id: uuid.UUID, db: Db, actor: Reader) -> ModelOut:
    row = model_svc.get_model(db, actor, model_id)
    latest = model_svc.get_latest_version(db, row.id)
    return _model_out(row, latest)


@router.patch("/models/{model_id}", response_model=ModelOut)
def patch_model(model_id: uuid.UUID, body: ModelUpdate, request: Request, db: Db, actor: Writer) -> ModelOut:
    row, latest = model_svc.update_model(
        db,
        actor,
        model_id,
        _settings(request),
        fields_set=set(body.model_fields_set),
        values=body.model_dump(),
        request_ip=client_ip(request),
    )
    return _model_out(row, latest)


@router.post("/models/{model_id}:archive", response_model=ModelOut)
def archive_model(model_id: uuid.UUID, request: Request, db: Db, actor: Writer) -> ModelOut:
    row = model_svc.archive_model(db, actor, model_id, request_ip=client_ip(request))
    latest = model_svc.get_latest_version(db, row.id)
    return _model_out(row, latest)


@router.post("/models/{model_id}/versions", response_model=ModelVersionOut, status_code=201)
def create_model_version(
    model_id: uuid.UUID, body: ModelVersionCreate, request: Request, db: Db, actor: Writer
) -> ModelVersionOut:
    version = model_svc.create_version(
        db,
        actor,
        model_id,
        _settings(request),
        resolved_revision=body.resolved_revision,
        parameters=body.parameters,
        capabilities=body.capabilities,
        endpoint_url=body.endpoint_url,
    )
    return _version_out(version)


@router.get("/models/{model_id}/versions", response_model=ModelVersionListOut)
def list_model_versions(
    model_id: uuid.UUID,
    db: Db,
    actor: Reader,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> ModelVersionListOut:
    rows, next_cursor = model_svc.list_versions(db, actor, model_id, limit=limit, cursor=cursor)
    return ModelVersionListOut(items=[_version_out(row) for row in rows], next_cursor=next_cursor)


@router.get("/model-versions/{version_id}", response_model=ModelVersionOut)
def get_model_version(version_id: uuid.UUID, db: Db, actor: Reader) -> ModelVersionOut:
    return _version_out(model_svc.get_version(db, actor, version_id))


@router.post("/models/{model_id}:test", response_model=ModelConnectionTestOut)
def test_model(model_id: uuid.UUID, request: Request, db: Db, actor: Writer) -> ModelConnectionTestOut:
    result, pinned, caps = model_svc.run_connection_test(db, actor, model_id, _settings(request))
    return ModelConnectionTestOut(
        healthy=result.healthy,
        detail=result.detail,
        latency_ms=result.latency_ms,
        resolved_revision=result.resolved_revision,
        revision_pinned=pinned,
        capabilities=caps,
    )
