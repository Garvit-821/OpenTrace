"""Security audit events (PRD §9.1, docs/architecture.md §4.1). Metadata never holds secrets or content."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from opentrace_server.db.models import AuditEvent

MAX_METADATA_KEYS = 20
MAX_VALUE_CHARS = 200


def _bounded(metadata: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in list((metadata or {}).items())[:MAX_METADATA_KEYS]:
        if isinstance(value, bool | int | float) or value is None:
            out[str(key)[:64]] = value
        else:
            out[str(key)[:64]] = str(value)[:MAX_VALUE_CHARS]
    return out


def record(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    actor_api_key_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: object | None = None,
    metadata: dict[str, Any] | None = None,
    client_ip: str | None = None,
) -> None:
    session.add(
        AuditEvent(
            workspace_id=workspace_id,
            action=action,
            actor_user_id=actor_user_id,
            actor_api_key_id=actor_api_key_id,
            project_id=project_id,
            resource_type=resource_type,
            resource_id=None if resource_id is None else str(resource_id),
            metadata_json=_bounded(metadata),
            client_ip=client_ip,
        )
    )
