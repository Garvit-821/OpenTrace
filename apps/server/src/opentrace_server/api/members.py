"""Member management (signed-in admins only; no public signup)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opentrace_server.api.auth import EMAIL, NO_NUL
from opentrace_server.api.deps import Principal, client_ip, get_db, require_admin_user
from opentrace_server.db.models import User, WorkspaceMember
from opentrace_server.security import passwords
from opentrace_server.services import audit, members

router = APIRouter(tags=["members"])
Db = Annotated[Session, Depends(get_db)]
Admin = Annotated[Principal, Depends(require_admin_user)]
Role = Literal["owner", "admin", "member", "viewer"]


class MemberCreate(BaseModel):
    email: str = EMAIL
    password: str = Field(min_length=1, max_length=passwords.MAX_LENGTH, description="initial password")
    display_name: str | None = Field(default=None, max_length=120, pattern=NO_NUL)
    role: Role = "member"


class MemberUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str | None
    role: str
    is_active: bool


def _out(user: User, member: WorkspaceMember) -> MemberOut:
    return MemberOut(
        user_id=user.id, email=user.email, display_name=user.display_name, role=member.role, is_active=user.is_active
    )


@router.get("/members")
def list_members(db: Db, admin: Admin) -> list[MemberOut]:
    return [_out(u, m) for u, m in members.list_members(db, admin.workspace_id)]


@router.post("/members", status_code=201)
def create_member(body: MemberCreate, request: Request, db: Db, admin: Admin) -> MemberOut:
    user, member = members.create(
        db, admin, email=body.email, password=body.password, display_name=body.display_name, role=body.role
    )
    audit.record(
        db,
        workspace_id=admin.workspace_id,
        action="member.create",
        actor_user_id=admin.user_id,
        resource_type="user",
        resource_id=user.id,
        metadata={"role": member.role},
        client_ip=client_ip(request),
    )
    return _out(user, member)


@router.patch("/members/{user_id}")
def update_member(user_id: uuid.UUID, body: MemberUpdate, request: Request, db: Db, admin: Admin) -> MemberOut:
    user, member, actions = members.update_member(db, admin, user_id, role=body.role, is_active=body.is_active)
    for action in actions:
        audit.record(
            db,
            workspace_id=admin.workspace_id,
            action=action,
            actor_user_id=admin.user_id,
            resource_type="user",
            resource_id=user.id,
            metadata={"role": member.role},
            client_ip=client_ip(request),
        )
    return _out(user, member)
