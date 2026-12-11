"""Projects: creation, cursor-paginated listing, and audited settings updates (D-011, D-012)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from opentrace_server.api.deps import Principal, check_project_access, lock_active_admin
from opentrace_server.api.pagination import decode_ts_cursor, encode_ts_cursor
from opentrace_server.db.models import ApiKey, Project
from opentrace_server.errors import ApiError, not_found
from opentrace_server.services import auth


def _require_admin_actor(db: Session, actor: Principal) -> None:
    if "admin" not in actor.scopes:
        raise ApiError(403, "forbidden", "Only an admin can change capture or remote-judge settings.")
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


def create(
    db: Session,
    actor: Principal,
    *,
    name: str,
    slug: str | None,
    description: str | None,
    content_capture_enabled: bool | None,
    default_content_capture: bool,
    content_capture_violation: str,
    remote_judges_allowed: bool | None,
    min_slice_sample_count: int,
    observation_retention_days: int | None,
    content_retention_days: int | None,
    evaluation_output_retention_days: int | None,
) -> Project:
    """Create a project in the actor's workspace with a unique slug."""
    if actor.key_project_id is not None:
        raise ApiError(403, "forbidden", "A project-scoped API key cannot create projects.")
    if content_capture_enabled is not None or remote_judges_allowed is not None:
        _require_admin_actor(db, actor)
    resolved_slug = slug if slug is not None else auth.slugify(name, fallback="project")
    project = Project(
        workspace_id=actor.workspace_id,
        name=name,
        slug=resolved_slug,
        description=description,
        content_capture_enabled=(
            content_capture_enabled if content_capture_enabled is not None else default_content_capture
        ),
        content_capture_violation=content_capture_violation,
        remote_judges_allowed=remote_judges_allowed if remote_judges_allowed is not None else False,
        min_slice_sample_count=min_slice_sample_count,
        observation_retention_days=observation_retention_days,
        content_retention_days=content_retention_days,
        evaluation_output_retention_days=evaluation_output_retention_days,
    )
    try:
        with db.begin_nested():
            db.add(project)
            db.flush()
    except IntegrityError:
        raise ApiError(409, "slug_taken", "A project with this slug already exists.") from None
    return project


def get(db: Session, actor: Principal, project_id: uuid.UUID, *, for_update: bool = False) -> Project:
    check_project_access(actor, project_id)
    stmt = select(Project).where(
        Project.id == project_id, Project.workspace_id == actor.workspace_id, Project.deleted_at.is_(None)
    )
    if for_update:
        stmt = stmt.with_for_update()
    project = db.scalar(stmt)
    if project is None:
        raise not_found("project")
    return project


def list_projects(db: Session, actor: Principal, *, limit: int, cursor: str | None) -> tuple[list[Project], str | None]:
    stmt = select(Project).where(Project.workspace_id == actor.workspace_id, Project.deleted_at.is_(None))
    if actor.key_project_id is not None:
        stmt = stmt.where(Project.id == actor.key_project_id)
    if cursor is not None:
        cursor_ts, cursor_id = decode_ts_cursor(cursor)
        stmt = stmt.where(
            or_(
                Project.created_at < cursor_ts,
                and_(Project.created_at == cursor_ts, Project.id < cursor_id),
            )
        )
    rows = list(db.scalars(stmt.order_by(Project.created_at.desc(), Project.id.desc()).limit(limit + 1)))
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_ts_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
    return items, next_cursor


def update(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    fields_set: set[str],
    values: dict[str, Any],
) -> tuple[Project, list[tuple[str, dict[str, Any]]]]:
    """Update mutable project settings and return `(project, [(audit_action, metadata), ...])`."""
    check_project_access(actor, project_id)
    admin_fields = fields_set & {"content_capture_enabled", "remote_judges_allowed"}
    if admin_fields:
        _require_admin_actor(db, actor)
    project = get(db, actor, project_id, for_update=True)

    audits: list[tuple[str, dict[str, Any]]] = []
    other_changed: list[str] = []
    for field in sorted(fields_set):
        new_val = values[field]
        old_val = getattr(project, field)
        if new_val == old_val:
            continue
        setattr(project, field, new_val)
        if field == "content_capture_enabled":
            audits.append(("project.content_capture_change", {"enabled": bool(new_val)}))
        elif field == "remote_judges_allowed":
            audits.append(("project.remote_judges_change", {"allowed": bool(new_val)}))
        else:
            other_changed.append(field)
    if other_changed:
        audits.append(("project.settings_update", {"fields": ",".join(other_changed)}))
    if audits:
        db.flush()
    return project, audits
