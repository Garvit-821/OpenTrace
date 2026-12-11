"""API keys: `otk_<8-char id>_<secret>`, shown once, stored as prefix + SHA-256 (D-015)."""

from __future__ import annotations

import secrets
import string
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from opentrace_server.api.deps import lock_active_admin
from opentrace_server.db.models import ApiKey, Project
from opentrace_server.errors import ApiError, not_found
from opentrace_server.security import tokens

_ALPHABET = string.ascii_lowercase + string.digits


def _new_key() -> tuple[str, str]:
    prefix = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    return prefix, f"otk_{prefix}_{tokens.new_token(32)}"


def create(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    name: str,
    scopes: list[str],
    project_id: uuid.UUID | None,
    expires_at: datetime | None,
    created_by: uuid.UUID | None,
    rotated_from: uuid.UUID | None = None,
) -> tuple[ApiKey, str]:
    """Create a key and return it with the raw value, which is never stored."""
    if created_by is not None and rotated_from is None:
        lock_active_admin(db, workspace_id, created_by)
    if (
        project_id is not None
        and db.scalar(
            select(Project.id).where(
                Project.id == project_id, Project.workspace_id == workspace_id, Project.deleted_at.is_(None)
            )
        )
        is None
    ):
        raise not_found("project")
    if expires_at is not None:
        if expires_at.tzinfo is None:
            raise ApiError(422, "validation_error", "expires_at must include a timezone.")
        if expires_at <= datetime.now(UTC):
            raise ApiError(422, "validation_error", "expires_at must be in the future.")
    prefix, raw = _new_key()
    key = ApiKey(
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        key_prefix=prefix,
        key_hash=tokens.token_hash(raw),
        scopes=sorted(set(scopes)),
        created_by_user_id=created_by,
        expires_at=expires_at,
        rotated_from_id=rotated_from,
    )
    db.add(key)
    db.flush()
    return key, raw


def get(db: Session, workspace_id: uuid.UUID, key_id: uuid.UUID, *, for_update: bool = False) -> ApiKey:
    query = select(ApiKey).where(ApiKey.id == key_id, ApiKey.workspace_id == workspace_id)
    key = db.scalar(query.with_for_update() if for_update else query)
    if key is None:
        raise not_found("api key")
    return key


def list_keys(db: Session, workspace_id: uuid.UUID) -> list[ApiKey]:
    stmt = (
        select(ApiKey).where(ApiKey.workspace_id == workspace_id).order_by(ApiKey.created_at.desc(), ApiKey.id.desc())
    )
    return list(db.scalars(stmt))


def revoke(db: Session, key: ApiKey) -> None:
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)


def rotate(db: Session, key: ApiKey, created_by: uuid.UUID | None) -> tuple[ApiKey, str]:
    """Issue a replacement with the same name, scopes, project and expiry, then revoke the old key."""
    if key.revoked_at is not None:
        raise ApiError(409, "api_key_revoked", "A revoked key cannot be rotated.")
    if key.expires_at is not None and key.expires_at <= datetime.now(UTC):
        raise ApiError(409, "api_key_expired", "An expired key cannot be rotated.")
    new_key, raw = create(
        db,
        workspace_id=key.workspace_id,
        name=key.name,
        scopes=list(key.scopes),
        project_id=key.project_id,
        expires_at=key.expires_at,
        created_by=created_by,
        rotated_from=key.id,
    )
    revoke(db, key)
    return new_key, raw


def revoke_for_user(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID, keep_scopes: frozenset[str] | None
) -> int:
    """Revoke a user's keys: all of them, or (with keep_scopes) those whose scopes exceed the allowed set."""
    now = datetime.now(UTC)
    query = (
        select(ApiKey)
        .where(ApiKey.workspace_id == workspace_id, ApiKey.created_by_user_id == user_id, ApiKey.revoked_at.is_(None))
        .order_by(ApiKey.id)
        .with_for_update()
    )
    doomed = [k.id for k in db.scalars(query) if keep_scopes is None or not set(k.scopes) <= keep_scopes]
    if doomed:
        db.execute(update(ApiKey).where(ApiKey.id.in_(doomed)).values(revoked_at=now))
    return len(doomed)
