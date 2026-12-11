"""Owner bootstrap, login and sessions (D-015)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from opentrace_server.api.deps import SESSION_ABSOLUTE
from opentrace_server.db.models import User, UserSession, Workspace, WorkspaceMember
from opentrace_server.security import passwords, tokens

SETUP_LOCK_KEY = 0x4F54_5345_5455  # "OTSETU": serializes concurrent first-run setups


@dataclass(frozen=True)
class Login:
    user: User
    workspace: Workspace
    role: str
    session_token: str
    csrf_token: str


def slugify(name: str, *, fallback: str = "workspace") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:48].rstrip("-") or fallback


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def create_owner(
    db: Session, *, email: str, password: str, display_name: str | None, workspace_name: str
) -> User | None:
    """Create the first owner and workspace. Returns None when a user already exists."""
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SETUP_LOCK_KEY})
    if user_count(db):
        return None
    workspace = Workspace(name=workspace_name, slug=slugify(workspace_name))
    user = User(email=email, display_name=display_name, password_hash=passwords.hash_password(password))
    db.add_all([workspace, user])
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    return user


def find_user(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.lower()))


def check_credentials(db: Session, email: str, password: str) -> User | None:
    user = find_user(db, email)
    # Always verify against some hash so timing does not reveal whether the account exists.
    ok = passwords.verify_password(user.password_hash if user else passwords.DUMMY_HASH, password)
    if not (user and ok and user.is_active):
        return None
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(password)
    return user


def open_session(db: Session, user: User, *, client_ip: str | None, user_agent: str | None) -> Login | None:
    """Start a session in the user's first workspace. None when the user has no membership."""
    row = db.execute(
        select(WorkspaceMember, Workspace)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(WorkspaceMember.created_at)
    ).first()
    if row is None:
        return None
    member, workspace = row
    now = datetime.now(UTC)
    session_token, csrf_token = tokens.new_token(), tokens.new_token()
    db.add(
        UserSession(
            workspace_id=workspace.id,
            user_id=user.id,
            token_hash=tokens.token_hash(session_token),
            expires_at=now + SESSION_ABSOLUTE,
            last_seen_at=now,
            client_ip=client_ip,
            user_agent=(user_agent or "")[:300] or None,
        )
    )
    user.last_login_at = now
    return Login(user=user, workspace=workspace, role=member.role, session_token=session_token, csrf_token=csrf_token)


def revoke_session(db: Session, session_id: uuid.UUID) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
