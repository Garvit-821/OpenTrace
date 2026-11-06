"""Request-scoped helpers: who is calling, and CSRF protection for cookie sessions (D-015)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from opentrace_server.db.models import User, UserSession, WorkspaceMember
from opentrace_server.errors import ApiError
from opentrace_server.security import tokens

SESSION_COOKIE = "ot_session"
CSRF_COOKIE = "ot_csrf"
CSRF_HEADER = "X-CSRF-Token"
SESSION_IDLE = timedelta(hours=12)
SESSION_ABSOLUTE = timedelta(days=7)
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
ROLE_RANK = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}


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
        scopes=frozenset({"read", "write", "ingest", "admin"}),
    )


def require_principal(request: Request, db: Annotated[Session, Depends(get_db)]) -> Principal:
    principal = session_principal(request, db)
    if principal is None:
        raise ApiError(401, "unauthenticated", "Authentication required.")
    return principal
