"""API key management (signed-in admins only)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from opentrace_server.api.auth import NO_NUL
from opentrace_server.api.deps import Principal, client_ip, get_db, lock_active_admin, require_admin_user
from opentrace_server.db.models import ApiKey
from opentrace_server.services import api_keys, audit

router = APIRouter(tags=["api-keys"])
Db = Annotated[Session, Depends(get_db)]
Admin = Annotated[Principal, Depends(require_admin_user)]
Scope = Literal["read", "write", "ingest", "admin"]


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=NO_NUL)
    scopes: list[Scope] = Field(min_length=1)
    project_id: uuid.UUID | None = Field(default=None, description="restrict the key to one project (recommended)")
    expires_at: AwareDatetime | None = None


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    project_id: uuid.UUID | None
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    rotated_from_id: uuid.UUID | None


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="the full key; shown only in this response")


def _out(key: ApiKey) -> dict[str, object]:
    return {f: getattr(key, f) for f in ApiKeyOut.model_fields}


def _audit(db: Session, request: Request, admin: Principal, action: str, key: ApiKey, **meta: object) -> None:
    audit.record(
        db,
        workspace_id=admin.workspace_id,
        action=action,
        actor_user_id=admin.user_id,
        project_id=key.project_id,
        resource_type="api_key",
        resource_id=key.id,
        metadata={"key_prefix": key.key_prefix, "scopes": ",".join(key.scopes), **meta},
        client_ip=client_ip(request),
    )


@router.get("/api-keys")
def list_api_keys(db: Db, admin: Admin) -> list[ApiKeyOut]:
    return [ApiKeyOut(**_out(k)) for k in api_keys.list_keys(db, admin.workspace_id)]


@router.post("/api-keys", status_code=201)
def create_api_key(body: ApiKeyCreate, request: Request, db: Db, admin: Admin) -> ApiKeyCreated:
    key, raw = api_keys.create(
        db,
        workspace_id=admin.workspace_id,
        name=body.name,
        scopes=list(body.scopes),
        project_id=body.project_id,
        expires_at=body.expires_at,
        created_by=admin.user_id,
    )
    _audit(db, request, admin, "api_key.create", key)
    return ApiKeyCreated(**_out(key), key=raw)


@router.post("/api-keys/{key_id}:revoke")
def revoke_api_key(key_id: uuid.UUID, request: Request, db: Db, admin: Admin) -> ApiKeyOut:
    if admin.user_id is not None:
        lock_active_admin(db, admin.workspace_id, admin.user_id)
    key = api_keys.get(db, admin.workspace_id, key_id, for_update=True)
    already = key.revoked_at is not None
    api_keys.revoke(db, key)
    if not already:
        _audit(db, request, admin, "api_key.revoke", key)
    return ApiKeyOut(**_out(key))


@router.post("/api-keys/{key_id}:rotate", status_code=201)
def rotate_api_key(key_id: uuid.UUID, request: Request, db: Db, admin: Admin) -> ApiKeyCreated:
    if admin.user_id is not None:
        lock_active_admin(db, admin.workspace_id, admin.user_id)
    old = api_keys.get(db, admin.workspace_id, key_id, for_update=True)
    new, raw = api_keys.rotate(db, old, admin.user_id)
    _audit(db, request, admin, "api_key.rotate", new, replaced_prefix=old.key_prefix)
    return ApiKeyCreated(**_out(new), key=raw)
