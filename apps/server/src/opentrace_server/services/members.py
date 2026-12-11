"""Workspace members: admins create users, change roles and deactivate them (D-015)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from opentrace_server.api.deps import ROLE_RANK, ROLE_SCOPES, Principal, lock_active_admin
from opentrace_server.db.models import User, UserSession, WorkspaceMember
from opentrace_server.errors import ApiError, not_found
from opentrace_server.security import passwords
from opentrace_server.services import api_keys


def list_members(db: Session, workspace_id: uuid.UUID) -> list[tuple[User, WorkspaceMember]]:
    rows = db.execute(
        select(User, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(User.created_at, User.id)
    ).all()
    return [(r[0], r[1]) for r in rows]


def create(
    db: Session,
    actor: Principal,
    *,
    email: str,
    password: str,
    display_name: str | None,
    role: str,
) -> tuple[User, WorkspaceMember]:
    if actor.user_id is None:
        raise ApiError(403, "forbidden", "This action needs a signed-in admin.")
    actor_role = lock_active_admin(db, actor.workspace_id, actor.user_id)
    if role == "owner" and actor_role != "owner":
        raise ApiError(403, "forbidden", "Only an owner can grant the owner role.")
    problem = passwords.validate_new_password(password)
    if problem:
        raise ApiError(422, "weak_password", problem)
    user = User(email=email, display_name=display_name, password_hash=passwords.hash_password(password))
    try:
        with db.begin_nested():
            db.add(user)
            db.flush()
    except IntegrityError:
        raise ApiError(409, "email_taken", "A user with this email already exists.") from None
    member = WorkspaceMember(workspace_id=actor.workspace_id, user_id=user.id, role=role)
    db.add(member)
    db.flush()
    return user, member


def _lock_member_pair(
    db: Session, workspace_id: uuid.UUID, uid: uuid.UUID, *, for_update: bool
) -> tuple[User, WorkspaceMember] | None:
    row = db.execute(
        select(User, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id, User.id == uid)
        .with_for_update(read=not for_update)
    ).first()
    return (row[0], row[1]) if row is not None else None


def update_member(
    db: Session,
    actor: Principal,
    user_id: uuid.UUID,
    *,
    role: str | None,
    is_active: bool | None,
) -> tuple[User, WorkspaceMember, list[str]]:
    """Apply a role and/or activation change. Returns the audit actions that happened."""
    if actor.user_id is None:
        raise ApiError(403, "forbidden", "This action needs a signed-in admin.")
    # Lock every owner row first: concurrent owner changes then run one at a time.
    owners = list(
        db.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == actor.workspace_id, WorkspaceMember.role == "owner")
            .order_by(WorkspaceMember.user_id)
            .with_for_update()
        )
    )
    # Lock actor and target in deterministic UUID order to prevent deadlocks.
    locked: dict[uuid.UUID, tuple[User, WorkspaceMember] | None] = {}
    for uid in sorted({actor.user_id, user_id}):
        locked[uid] = _lock_member_pair(db, actor.workspace_id, uid, for_update=(uid == user_id))
    actor_row = locked[actor.user_id]
    if actor_row is None or not actor_row[0].is_active:
        raise ApiError(401, "unauthenticated", "Authentication required.")
    actor_role = actor_row[1].role
    if ROLE_RANK[actor_role] < ROLE_RANK["admin"]:
        raise ApiError(403, "forbidden", "This action needs a signed-in admin.")
    row = locked[user_id]
    if row is None:
        raise not_found("member")
    user, member = row
    new_role = role if role is not None else member.role
    new_active = is_active if is_active is not None else user.is_active
    touches_owner = member.role == "owner" or new_role == "owner"
    if touches_owner and (new_role != member.role or new_active != user.is_active) and actor_role != "owner":
        raise ApiError(403, "forbidden", "Only an owner can change an owner.")
    if member.role == "owner" and user.is_active and (new_role != "owner" or not new_active):
        active_owner_ids = set(
            db.scalars(select(User.id).where(User.id.in_([o.user_id for o in owners]), User.is_active.is_(True)))
        )
        if active_owner_ids <= {user.id}:
            raise ApiError(409, "last_owner", "The last active owner cannot be demoted or deactivated.")

    actions: list[str] = []
    if new_role != member.role:
        member.role = new_role
        api_keys.revoke_for_user(db, actor.workspace_id, user.id, keep_scopes=ROLE_SCOPES[new_role])
        actions.append("member.role_change")
    if new_active != user.is_active:
        user.is_active = new_active
        if not new_active:
            db.execute(
                update(UserSession)
                .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
            api_keys.revoke_for_user(db, actor.workspace_id, user.id, keep_scopes=None)
            actions.append("member.deactivate")
        else:
            actions.append("member.reactivate")
    return user, member, actions
