"""Request-scoped helpers: who is calling, and CSRF protection for cookie sessions (D-015)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from opentrace_server.db.models import ApiKey, User, UserSession, WorkspaceMember
from opentrace_server.errors import ApiError
from opentrace_server.security import tokens

SESSION_COOKIE = "ot_session"
CSRF_COOKIE = "ot_csrf"
CSRF_HEADER = "X-CSRF-Token"
SESSION_IDLE = timedelta(hours=12)
SESSION_ABSOLUTE = timedelta(days=7)
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
ROLE_RANK = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}
ALL_SCOPES = frozenset({"read", "write", "ingest", "admin"})
# Scopes a role may hold or grant to API keys (D-015).
ROLE_SCOPES = {
    "viewer": frozenset({"read"}),
    "member": frozenset({"read", "write", "ingest"}),
    "admin": ALL_SCOPES,
    "owner": ALL_SCOPES,
}
KEY_TOUCH_INTERVAL = timedelta(minutes=1)


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID | None
    workspace_id: uuid.UUID
    role: str
    session_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    key_project_id: uuid.UUID | None = None
    scopes: frozenset[str] = field(default_factory=frozenset)

    def at_least(self, role: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[role]


def get_db(request: Request) -> Iterator[Session]:
    """One transaction per request: commit on success, roll back on any error."""
    session: Session = request.app.state.sessions()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


# `scope="function"` ensures yield teardown (`session.commit()`) finishes before HTTP response
# bytes are flushed to clients, avoiding immediate post-write read races (e.g. POST /api-keys).
Db = Annotated[Session, Depends(get_db, scope="function")]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def session_principal(request: Request, db: Session) -> Principal | None:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    now = datetime.now(UTC)
    row = db.execute(
        select(UserSession, User, WorkspaceMember)
        .join(User, User.id == UserSession.user_id)
        .join(
            WorkspaceMember,
            (WorkspaceMember.user_id == User.id) & (WorkspaceMember.workspace_id == UserSession.workspace_id),
        )
        .where(UserSession.token_hash == tokens.token_hash(raw), UserSession.revoked_at.is_(None))
    ).first()
    if row is None:
        return None
    sess, user, member = row
    if not user.is_active or sess.expires_at <= now or sess.last_seen_at + SESSION_IDLE <= now:
        return None
    if now - sess.last_seen_at > timedelta(minutes=5):  # avoid a write on every request
        db.execute(update(UserSession).where(UserSession.id == sess.id).values(last_seen_at=now))
    if request.method in UNSAFE_METHODS:
        header, cookie = request.headers.get(CSRF_HEADER, ""), request.cookies.get(CSRF_COOKIE, "")
        if not header or not cookie or not tokens.same(header, cookie):
            raise ApiError(403, "csrf_failed", "Missing or invalid CSRF token.")
    return Principal(
        user_id=user.id,
        workspace_id=sess.workspace_id,
        role=member.role,
        session_id=sess.id,
        scopes=ROLE_SCOPES[member.role],
    )


def parse_api_key(raw: str) -> str | None:
    """Return the key prefix of a well-formed `otk_<8 chars>_<secret>` key, else None."""
    parts = raw.split("_", 2)
    if len(parts) == 3 and parts[0] == "otk" and len(parts[1]) == 8 and parts[1].isalnum() and len(parts[2]) >= 32:
        return parts[1]
    return None


def api_key_principal(request: Request, db: Session) -> Principal | None:
    header = request.headers.get("Authorization")
    if not header:
        return None
    scheme, sep, token = header.partition(" ")
    if scheme.lower() != "bearer" or not sep:
        raise ApiError(401, "invalid_api_key", "The API key is invalid, expired or revoked.")
    raw = token.strip()
    prefix = parse_api_key(raw)
    key = db.scalar(select(ApiKey).where(ApiKey.key_prefix == prefix)) if prefix else None
    now = datetime.now(UTC)
    # Hash comparison runs even for unknown prefixes so timing does not reveal which prefixes exist.
    valid = tokens.same(tokens.token_hash(raw), key.key_hash if key else "0" * 64)
    if key is None or not valid or key.revoked_at is not None or (key.expires_at and key.expires_at <= now):
        raise ApiError(401, "invalid_api_key", "The API key is invalid, expired or revoked.")
    if key.last_used_at is None or now - key.last_used_at > KEY_TOUCH_INTERVAL:
        db.execute(update(ApiKey).where(ApiKey.id == key.id).values(last_used_at=now))
    scopes = frozenset(key.scopes)
    role = "admin" if "admin" in scopes else "member" if scopes & {"write", "ingest"} else "viewer"
    return Principal(
        user_id=None,
        workspace_id=key.workspace_id,
        role=role,
        api_key_id=key.id,
        key_project_id=key.project_id,
        scopes=scopes,
    )


def require_principal(request: Request, db: Db) -> Principal:
    # An explicit API key wins over ambient cookies, so SDK calls never need CSRF tokens.
    principal = api_key_principal(request, db) or session_principal(request, db)
    if principal is None:
        raise ApiError(401, "unauthenticated", "Authentication required.")
    return principal


def require_scope(scope: str) -> Callable[..., Principal]:
    """Dependency: the caller must hold `scope` (403 otherwise)."""

    def dependency(principal: Annotated[Principal, Depends(require_principal)]) -> Principal:
        if scope not in principal.scopes:
            raise ApiError(403, "forbidden", f"This action needs the `{scope}` scope.")
        return principal

    return dependency


def require_admin_user(principal: Annotated[Principal, Depends(require_principal)]) -> Principal:
    """Dependency: a signed-in admin or owner. API keys cannot manage keys or members."""
    if principal.user_id is None or not principal.at_least("admin"):
        raise ApiError(403, "forbidden", "This action needs a signed-in admin.")
    return principal


def check_project_access(principal: Principal, project_id: uuid.UUID) -> None:
    """A project-scoped key reaches only its project; anything else looks like it does not exist."""
    if principal.key_project_id is not None and principal.key_project_id != project_id:
        raise ApiError(404, "not_found", "project not found")


def lock_active_admin(db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID) -> str:
    """Lock the acting user/membership FOR SHARE and return their current role, rejecting revoked admins."""
    row = db.execute(
        select(User, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id, User.id == user_id)
        .with_for_update(read=True)
    ).first()
    if row is None or not row[0].is_active:
        raise ApiError(401, "unauthenticated", "Authentication required.")
    role = row[1].role
    if ROLE_RANK[role] < ROLE_RANK["admin"]:
        raise ApiError(403, "forbidden", "This action needs a signed-in admin.")
    return role


def require_active_admin_actor(db: Session, actor: Principal, *, message: str) -> None:
    """Verify `actor` currently holds an active admin role or unexpired/unrevoked admin API key."""
    if "admin" not in actor.scopes:
        raise ApiError(403, "forbidden", message)
    if actor.user_id is not None:
        lock_active_admin(db, actor.workspace_id, actor.user_id)
    elif actor.api_key_id is not None:
        key = db.scalar(
            select(ApiKey)
            .where(ApiKey.id == actor.api_key_id, ApiKey.workspace_id == actor.workspace_id)
            .with_for_update(read=True)
        )
        if (
            key is None
            or key.revoked_at is not None
            or (key.expires_at is not None and key.expires_at <= datetime.now(UTC))
            or "admin" not in key.scopes
        ):
            raise ApiError(401, "invalid_api_key", "The API key is invalid, expired or revoked.")
    else:
        raise ApiError(401, "unauthenticated", "Authentication required.")
