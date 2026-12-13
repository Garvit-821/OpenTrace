"""Artifact metadata and authorized content streaming (SEC-07, PRIV-07, D-012)."""

from __future__ import annotations

import contextlib
import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import BinaryIO

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from opentrace_core.ids import new_id
from opentrace_server.api.deps import Principal, check_project_access, require_active_admin_actor
from opentrace_server.db.models import Artifact, Project
from opentrace_server.db.models.projects import ARTIFACT_KINDS
from opentrace_server.errors import ApiError, not_found
from opentrace_server.storage import (
    ArtifactNotFoundError,
    ArtifactStore,
    PayloadTooLargeError,
    UnsafeStorageKeyError,
    safe_storage_key,
)

_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,63}$")


def normalize_media_type(raw: str | None, *, allow_parameters: bool = False) -> str:
    """Validate and normalize a MIME type, rejecting control characters and disallowed parameters."""
    if raw is None:
        return "application/octet-stream"
    if "\r" in raw or "\n" in raw or "\x00" in raw:
        raise ApiError(422, "validation_error", "Invalid media_type.")
    candidate = (raw.split(";", 1)[0] if allow_parameters else raw).strip().lower()
    if not _MIME_RE.fullmatch(candidate):
        raise ApiError(422, "validation_error", "Invalid media_type.")
    return candidate


def _register_rollback_cleanup(db: Session, store: ArtifactStore, storage_key: str) -> None:
    """Delete an uncommitted artifact file if the active SQLAlchemy session rolls back."""

    def _on_rollback(_session: Session) -> None:
        with contextlib.suppress(Exception):
            store.delete(storage_key)

    def _on_commit(_session: Session) -> None:
        with contextlib.suppress(Exception):
            event.remove(db, "after_rollback", _on_rollback)

    event.listen(db, "after_rollback", _on_rollback, once=True)
    event.listen(db, "after_commit", _on_commit, once=True)


def create_artifact(
    db: Session,
    store: ArtifactStore,
    actor: Principal,
    *,
    project_id: uuid.UUID | None,
    kind: str,
    media_type: str,
    media_type_from_header: bool = False,
    sensitive: bool,
    chunks: Iterable[bytes],
    max_bytes: int,
    expires_at: datetime | None = None,
) -> Artifact:
    """Atomically store artifact bytes under a server-owned key and persist metadata."""
    if kind not in ARTIFACT_KINDS:
        raise ApiError(422, "validation_error", "Invalid artifact kind.")
    normalized_type = normalize_media_type(media_type, allow_parameters=media_type_from_header)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            raise ApiError(422, "validation_error", "expires_at must include a timezone.")
        if expires_at <= datetime.now(UTC):
            raise ApiError(422, "validation_error", "expires_at must be in the future.")
    if actor.key_project_id is not None:
        if project_id is None:
            raise ApiError(403, "forbidden", "A project-scoped API key must specify its project.")
        check_project_access(actor, project_id)
    if project_id is not None:
        project_exists = db.scalar(
            select(Project.id)
            .where(Project.id == project_id, Project.workspace_id == actor.workspace_id, Project.deleted_at.is_(None))
            .with_for_update(read=True)
        )
        if project_exists is None:
            raise not_found("project")

    artifact_id = new_id()
    key = safe_storage_key(actor.workspace_id, project_id, artifact_id, kind)
    try:
        stored = store.put_stream(key, chunks, max_bytes=max_bytes)
    except PayloadTooLargeError:
        raise ApiError(413, "payload_too_large", "Artifact exceeds maximum upload size.") from None

    _register_rollback_cleanup(db, store, stored.storage_key)
    artifact = Artifact(
        id=artifact_id,
        workspace_id=actor.workspace_id,
        project_id=project_id,
        kind=kind,
        storage_backend=store.backend,
        storage_key=stored.storage_key,
        media_type=normalized_type,
        byte_size=stored.byte_size,
        sha256=stored.sha256,
        sensitive=sensitive,
        created_by_user_id=actor.user_id,
        created_by_api_key_id=actor.api_key_id,
        expires_at=expires_at,
    )
    try:
        db.add(artifact)
        db.flush()
    except BaseException:
        with contextlib.suppress(Exception):
            store.delete(stored.storage_key)
        raise
    return artifact


def get_artifact(db: Session, actor: Principal, artifact_id: uuid.UUID) -> Artifact:
    """Return an active, non-expired artifact visible to `actor`, or 404."""
    artifact = db.scalar(
        select(Artifact).where(
            Artifact.id == artifact_id,
            Artifact.workspace_id == actor.workspace_id,
            Artifact.deleted_at.is_(None),
        )
    )
    if artifact is None:
        raise not_found("artifact")
    if artifact.expires_at is not None and artifact.expires_at <= datetime.now(UTC):
        raise not_found("artifact")
    if artifact.project_id is not None:
        if actor.key_project_id is not None and actor.key_project_id != artifact.project_id:
            raise not_found("artifact")
        project_active = db.scalar(
            select(Project.id).where(
                Project.id == artifact.project_id,
                Project.workspace_id == actor.workspace_id,
                Project.deleted_at.is_(None),
            )
        )
        if project_active is None:
            raise not_found("artifact")
    elif actor.key_project_id is not None:
        raise not_found("artifact")
    return artifact


def open_artifact_content(
    db: Session, store: ArtifactStore, actor: Principal, artifact_id: uuid.UUID
) -> tuple[Artifact, BinaryIO]:
    """Authorize and open a binary stream for `artifact_id`."""
    artifact = get_artifact(db, actor, artifact_id)
    if artifact.sensitive:
        require_active_admin_actor(db, actor, message="Downloading sensitive artifacts requires an admin.")
    if artifact.storage_backend != store.backend:
        raise ApiError(500, "internal_error", "Artifact storage backend mismatch.")
    try:
        stream = store.open(artifact.storage_key)
    except (ArtifactNotFoundError, UnsafeStorageKeyError):
        raise not_found("artifact") from None
    return artifact, stream
