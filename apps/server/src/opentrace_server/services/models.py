"""Model registry service with immutable versions, secret references, and egress safety (M2-04, D-009, D-011)."""

from __future__ import annotations

import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opentrace_adapters import FakeAdapter, OllamaAdapter, OpenAICompatibleAdapter
from opentrace_adapters.ollama import DEFAULT_OLLAMA_BASE_URL
from opentrace_core.domain import HealthcheckResult, ModelCapabilities, ModelConfig
from opentrace_core.hashing import content_hash
from opentrace_core.protocols import ModelAdapter
from opentrace_server.api.deps import Principal, check_project_access, require_active_admin_actor
from opentrace_server.api.pagination import decode_ts_cursor, encode_ts_cursor
from opentrace_server.db.models import Model, ModelVersion, Project
from opentrace_server.errors import ApiError, not_found
from opentrace_server.security.egress import validate_endpoint_url
from opentrace_server.services import audit
from opentrace_server.settings import Settings

ProviderType = Literal["ollama", "openai_compatible", "transformers", "fake"]
EndpointScope = Literal["local", "remote"]

_ENV_REF_RE = re.compile(r"^env:[A-Za-z_][A-Za-z0-9_]{0,127}$")
_UNPINNED_ALIASES = frozenset({"latest", "main", "master", "head", "default", "stable", "beta", "nightly"})
_ADMIN_REMOTE_MSG = "Only an admin can configure remote model endpoints."


def validate_secret_ref(secret_ref: str | None) -> str | None:
    """Validate that `secret_ref` uses only `env:<VAR>` or `file:<PATH>` without literal secrets."""
    if secret_ref is None:
        return None
    if "\x00" in secret_ref or any(ord(ch) < 0x20 for ch in secret_ref):
        raise ApiError(422, "invalid_secret_ref", "secret_ref must use env:<NAME> or file:<PATH> format.")
    cleaned = secret_ref.strip()
    if _ENV_REF_RE.fullmatch(cleaned):
        return cleaned
    if cleaned.startswith("file:") and len(cleaned) <= 517:
        path_part = cleaned[5:]
        if path_part and not path_part.isspace() and ".." not in Path(path_part).parts:
            return cleaned
    raise ApiError(422, "invalid_secret_ref", "secret_ref must use env:<NAME> or file:<PATH> format.")


def _resolve_secret_value(secret_ref: str | None) -> str | None:
    if secret_ref is None:
        return None
    if secret_ref.startswith("env:"):
        val = os.environ.get(secret_ref[4:])
        return val if val else None
    if secret_ref.startswith("file:"):
        try:
            text = Path(secret_ref[5:]).read_text(encoding="utf-8").strip()
            return text or None
        except OSError:
            return None
    return None


def _redact_secret(text: str, secret_value: str | None, secret_ref: str | None) -> str:
    redacted = text
    if secret_value:
        redacted = redacted.replace(secret_value, "[REDACTED]")
    if secret_ref:
        redacted = redacted.replace(secret_ref, "[REDACTED_REF]")
    return redacted[:500]


def make_adapter(provider_type: str) -> ModelAdapter | None:
    if provider_type == "fake":
        return FakeAdapter()
    if provider_type == "ollama":
        return OllamaAdapter()
    if provider_type == "openai_compatible":
        return OpenAICompatibleAdapter()
    return None


def compute_revision_pinning(model_identifier: str, resolved_revision: str | None) -> tuple[str | None, bool]:
    """Return `(normalized_revision, revision_pinned)` flagging unpinned aliases or floating tags (D-009)."""
    rev = resolved_revision.strip() if isinstance(resolved_revision, str) and resolved_revision.strip() else None
    if rev is not None:
        if rev.lower() in _UNPINNED_ALIASES:
            return rev, False
        return rev, True
    if "@sha256:" in model_identifier:
        digest = model_identifier.split("@", 1)[1].strip()
        if digest:
            return digest, True
    return None, False


def compute_version_config_hash(
    *,
    provider_type: str,
    model_identifier: str,
    resolved_revision: str | None,
    revision_pinned: bool,
    endpoint_url: str | None,
    endpoint_scope: str,
    secret_ref: str | None,
    capabilities: dict[str, Any],
    parameters: dict[str, Any],
) -> str:
    payload: dict[str, Any] = {
        "provider_type": provider_type,
        "model_identifier": model_identifier,
        "resolved_revision": resolved_revision,
        "revision_pinned": revision_pinned,
        "endpoint_url": endpoint_url,
        "endpoint_scope": endpoint_scope,
        "secret_ref_set": secret_ref is not None,
        "capabilities": capabilities,
        "parameters": parameters,
    }
    if secret_ref is not None:
        payload["secret_ref_digest"] = content_hash({"secret_ref": secret_ref})
    return content_hash(payload)


def _require_project(db: Session, actor: Principal, project_id: uuid.UUID) -> Project:
    check_project_access(actor, project_id)
    project = db.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == actor.workspace_id,
            Project.deleted_at.is_(None),
        )
    )
    if project is None:
        raise not_found("project")
    return project


def _validate_and_normalize_model_config(
    *,
    provider_type: ProviderType,
    model_identifier: str,
    endpoint_url: str | None,
    endpoint_scope: EndpointScope,
    secret_ref: str | None,
    capabilities: dict[str, Any],
    parameters: dict[str, Any],
    settings: Settings,
) -> tuple[str | None, dict[str, Any]]:
    normalized_url: str | None = None
    if provider_type in ("fake", "transformers"):
        if endpoint_url is not None and endpoint_url.strip():
            raise ApiError(422, "validation_error", f"Provider {provider_type!r} does not accept an endpoint_url.")
    else:
        raw_url = endpoint_url.strip() if isinstance(endpoint_url, str) and endpoint_url.strip() else None
        if raw_url is None:
            if provider_type == "ollama" and endpoint_scope == "local":
                raw_url = DEFAULT_OLLAMA_BASE_URL
            else:
                raise ApiError(422, "validation_error", f"Provider {provider_type!r} requires endpoint_url.")
        validated = validate_endpoint_url(
            raw_url,
            endpoint_scope=endpoint_scope,
            allowlist=settings.egress_allowlist,
            resolve_dns=True,
        )
        normalized_url = validated.url

    normalized_caps: dict[str, Any] = dict(capabilities)
    if normalized_caps:
        try:
            validated_caps = ModelCapabilities.model_validate(normalized_caps)
        except Exception:
            raise ApiError(422, "invalid_model_config", "Invalid model capabilities declaration.") from None
        normalized_caps = validated_caps.model_dump(mode="json")

    adapter = make_adapter(provider_type)
    if adapter is not None:
        if not normalized_caps:
            normalized_caps = adapter.capabilities().model_dump(mode="json")
        try:
            cfg = ModelConfig(
                provider_type=provider_type,
                model_identifier=model_identifier,
                endpoint_url=normalized_url,
                endpoint_scope=endpoint_scope,
                secret_ref=secret_ref,
                extra_params=dict(parameters),
            )
        except Exception as exc:
            safe_msg = _redact_secret(str(exc), None, secret_ref)
            raise ApiError(422, "invalid_model_config", safe_msg) from None
        result = adapter.validate_config(cfg)
        if not result.ok:
            msg = result.issues[0].message if result.issues else "Invalid model configuration."
            safe_msg = _redact_secret(msg, None, secret_ref)
            raise ApiError(422, "invalid_model_config", safe_msg)

    return normalized_url, normalized_caps


def _audit_endpoint_summary(endpoint_url: str | None) -> str | None:
    if not endpoint_url:
        return None
    from urllib.parse import urlsplit

    parsed = urlsplit(endpoint_url)
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else parsed.scheme


def _next_version_number(db: Session, model_id: uuid.UUID) -> int:
    current = db.scalar(select(func.max(ModelVersion.version_number)).where(ModelVersion.model_id == model_id))
    return int(current or 0) + 1


def create_model(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    settings: Settings,
    *,
    name: str,
    provider_type: ProviderType,
    model_identifier: str,
    endpoint_url: str | None,
    endpoint_scope: EndpointScope,
    secret_ref: str | None,
    capabilities: dict[str, Any],
    default_parameters: dict[str, Any],
    resolved_revision: str | None = None,
    request_ip: str | None = None,
) -> tuple[Model, ModelVersion]:
    """Create a project-scoped model together with its immutable initial ModelVersion v1."""
    _require_project(db, actor, project_id)
    if endpoint_scope == "remote":
        require_active_admin_actor(db, actor, message=_ADMIN_REMOTE_MSG)

    clean_secret_ref = validate_secret_ref(secret_ref)
    normalized_url, normalized_caps = _validate_and_normalize_model_config(
        provider_type=provider_type,
        model_identifier=model_identifier,
        endpoint_url=endpoint_url,
        endpoint_scope=endpoint_scope,
        secret_ref=clean_secret_ref,
        capabilities=capabilities,
        parameters=default_parameters,
        settings=settings,
    )
    revision, revision_pinned = compute_revision_pinning(model_identifier, resolved_revision)
    config_hash = compute_version_config_hash(
        provider_type=provider_type,
        model_identifier=model_identifier,
        resolved_revision=revision,
        revision_pinned=revision_pinned,
        endpoint_url=normalized_url,
        endpoint_scope=endpoint_scope,
        secret_ref=clean_secret_ref,
        capabilities=normalized_caps,
        parameters=dict(default_parameters),
    )

    model = Model(
        workspace_id=actor.workspace_id,
        project_id=project_id,
        name=name,
        provider_type=provider_type,
        model_identifier=model_identifier,
        endpoint_url=normalized_url,
        endpoint_scope=endpoint_scope,
        secret_ref=clean_secret_ref,
        capabilities_json=normalized_caps,
        default_parameters_json=dict(default_parameters),
        created_by_user_id=actor.user_id,
    )
    db.add(model)
    db.flush()

    version = ModelVersion(
        workspace_id=actor.workspace_id,
        project_id=project_id,
        model_id=model.id,
        version_number=1,
        provider_type=provider_type,
        model_identifier=model_identifier,
        resolved_revision=revision,
        revision_pinned=revision_pinned,
        endpoint_url=normalized_url,
        endpoint_scope=endpoint_scope,
        secret_ref_set=clean_secret_ref is not None,
        capabilities_json=normalized_caps,
        parameters_json=dict(default_parameters),
        config_hash=config_hash,
        created_by_user_id=actor.user_id,
    )
    db.add(version)
    audit.record(
        db,
        workspace_id=actor.workspace_id,
        action="model.create",
        actor_user_id=actor.user_id,
        actor_api_key_id=actor.api_key_id,
        project_id=project_id,
        resource_type="model",
        resource_id=model.id,
        metadata={
            "provider_type": provider_type,
            "endpoint_scope": endpoint_scope,
            "secret_ref_set": clean_secret_ref is not None,
        },
        client_ip=request_ip,
    )
    db.flush()
    return model, version


def get_model(db: Session, actor: Principal, model_id: uuid.UUID, *, for_update: bool = False) -> Model:
    stmt = select(Model).where(Model.id == model_id, Model.workspace_id == actor.workspace_id)
    if for_update:
        stmt = stmt.with_for_update()
    model = db.scalar(stmt)
    if model is None:
        raise not_found("model")
    _require_project(db, actor, model.project_id)
    return model


def get_latest_version(db: Session, model_id: uuid.UUID) -> ModelVersion | None:
    return db.scalar(
        select(ModelVersion)
        .where(ModelVersion.model_id == model_id)
        .order_by(ModelVersion.version_number.desc())
        .limit(1)
    )


def list_models(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    include_archived: bool = False,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[tuple[Model, ModelVersion | None]], str | None]:
    from sqlalchemy import and_, or_

    _require_project(db, actor, project_id)
    stmt = select(Model).where(Model.project_id == project_id, Model.workspace_id == actor.workspace_id)
    if not include_archived:
        stmt = stmt.where(Model.archived_at.is_(None))
    if cursor is not None:
        cursor_ts, cursor_id = decode_ts_cursor(cursor)
        stmt = stmt.where(or_(Model.created_at < cursor_ts, and_(Model.created_at == cursor_ts, Model.id < cursor_id)))
    rows = list(db.scalars(stmt.order_by(Model.created_at.desc(), Model.id.desc()).limit(limit + 1)))
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_ts_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
    result = [(item, get_latest_version(db, item.id)) for item in items]
    return result, next_cursor


def update_model(
    db: Session,
    actor: Principal,
    model_id: uuid.UUID,
    settings: Settings,
    *,
    fields_set: set[str],
    values: dict[str, Any],
    request_ip: str | None = None,
) -> tuple[Model, ModelVersion]:
    """Update a model, creating a new immutable ModelVersion when execution config changes (D-009)."""
    model = get_model(db, actor, model_id, for_update=True)
    if model.archived_at is not None:
        raise ApiError(409, "model_archived", "Archived models cannot be modified.")

    new_scope = cast(
        EndpointScope, values["endpoint_scope"] if "endpoint_scope" in fields_set else model.endpoint_scope
    )
    if model.endpoint_scope == "remote" or new_scope == "remote":
        require_active_admin_actor(db, actor, message=_ADMIN_REMOTE_MSG)

    old_url = model.endpoint_url
    old_scope = model.endpoint_scope
    old_secret_ref = model.secret_ref

    if "name" in fields_set and values["name"] is not None:
        model.name = values["name"]
    new_identifier = str(values["model_identifier"] if "model_identifier" in fields_set else model.model_identifier)
    new_endpoint_url = values["endpoint_url"] if "endpoint_url" in fields_set else model.endpoint_url
    new_secret_ref = validate_secret_ref(values["secret_ref"]) if "secret_ref" in fields_set else model.secret_ref
    new_capabilities = dict(values["capabilities"]) if "capabilities" in fields_set else dict(model.capabilities_json)
    new_parameters = (
        dict(values["default_parameters"])
        if "default_parameters" in fields_set
        else dict(model.default_parameters_json)
    )
    resolved_revision = values.get("resolved_revision") if "resolved_revision" in fields_set else None

    normalized_url, normalized_caps = _validate_and_normalize_model_config(
        provider_type=cast(ProviderType, model.provider_type),
        model_identifier=new_identifier,
        endpoint_url=new_endpoint_url,
        endpoint_scope=new_scope,
        secret_ref=new_secret_ref,
        capabilities=new_capabilities,
        parameters=new_parameters,
        settings=settings,
    )

    model.model_identifier = new_identifier
    model.endpoint_url = normalized_url
    model.endpoint_scope = new_scope
    model.secret_ref = new_secret_ref
    model.capabilities_json = normalized_caps
    model.default_parameters_json = new_parameters

    if normalized_url != old_url or new_scope != old_scope or new_secret_ref != old_secret_ref:
        audit.record(
            db,
            workspace_id=actor.workspace_id,
            action="model.endpoint_change",
            actor_user_id=actor.user_id,
            actor_api_key_id=actor.api_key_id,
            project_id=model.project_id,
            resource_type="model",
            resource_id=model.id,
            metadata={
                "endpoint_scope": new_scope,
                "endpoint_host": _audit_endpoint_summary(normalized_url),
                "secret_ref_changed": new_secret_ref != old_secret_ref,
            },
            client_ip=request_ip,
        )

    latest = get_latest_version(db, model.id)
    config_fields = {
        "model_identifier",
        "endpoint_url",
        "endpoint_scope",
        "secret_ref",
        "capabilities",
        "default_parameters",
        "resolved_revision",
    }
    if latest is None or bool(fields_set & config_fields):
        revision, revision_pinned = compute_revision_pinning(new_identifier, resolved_revision)
        config_hash = compute_version_config_hash(
            provider_type=model.provider_type,
            model_identifier=new_identifier,
            resolved_revision=revision,
            revision_pinned=revision_pinned,
            endpoint_url=normalized_url,
            endpoint_scope=new_scope,
            secret_ref=new_secret_ref,
            capabilities=normalized_caps,
            parameters=new_parameters,
        )
        latest = ModelVersion(
            workspace_id=actor.workspace_id,
            project_id=model.project_id,
            model_id=model.id,
            version_number=_next_version_number(db, model.id),
            provider_type=model.provider_type,
            model_identifier=new_identifier,
            resolved_revision=revision,
            revision_pinned=revision_pinned,
            endpoint_url=normalized_url,
            endpoint_scope=new_scope,
            secret_ref_set=new_secret_ref is not None,
            capabilities_json=normalized_caps,
            parameters_json=new_parameters,
            config_hash=config_hash,
            created_by_user_id=actor.user_id,
        )
        db.add(latest)
    db.flush()
    return model, latest


def archive_model(db: Session, actor: Principal, model_id: uuid.UUID, *, request_ip: str | None = None) -> Model:
    model = get_model(db, actor, model_id, for_update=True)
    if model.endpoint_scope == "remote":
        require_active_admin_actor(db, actor, message=_ADMIN_REMOTE_MSG)
    if model.archived_at is None:
        model.archived_at = datetime.now(UTC)
        audit.record(
            db,
            workspace_id=actor.workspace_id,
            action="model.archive",
            actor_user_id=actor.user_id,
            actor_api_key_id=actor.api_key_id,
            project_id=model.project_id,
            resource_type="model",
            resource_id=model.id,
            metadata={"provider_type": model.provider_type},
            client_ip=request_ip,
        )
        db.flush()
    return model


def create_version(
    db: Session,
    actor: Principal,
    model_id: uuid.UUID,
    settings: Settings,
    *,
    resolved_revision: str | None = None,
    parameters: dict[str, Any] | None = None,
    capabilities: dict[str, Any] | None = None,
    endpoint_url: str | None = None,
) -> ModelVersion:
    """Create a new immutable snapshot of a model configuration."""
    model = get_model(db, actor, model_id, for_update=True)
    if model.archived_at is not None:
        raise ApiError(409, "model_archived", "Cannot snapshot versions of an archived model.")

    effective_url = endpoint_url if endpoint_url is not None else model.endpoint_url
    effective_caps = dict(capabilities) if capabilities is not None else dict(model.capabilities_json)
    effective_params = dict(parameters) if parameters is not None else dict(model.default_parameters_json)

    if endpoint_url is not None and model.endpoint_scope == "remote":
        require_active_admin_actor(db, actor, message=_ADMIN_REMOTE_MSG)

    normalized_url, normalized_caps = _validate_and_normalize_model_config(
        provider_type=cast(ProviderType, model.provider_type),
        model_identifier=model.model_identifier,
        endpoint_url=effective_url,
        endpoint_scope=cast(EndpointScope, model.endpoint_scope),
        secret_ref=model.secret_ref,
        capabilities=effective_caps,
        parameters=effective_params,
        settings=settings,
    )
    revision, revision_pinned = compute_revision_pinning(model.model_identifier, resolved_revision)
    config_hash = compute_version_config_hash(
        provider_type=model.provider_type,
        model_identifier=model.model_identifier,
        resolved_revision=revision,
        revision_pinned=revision_pinned,
        endpoint_url=normalized_url,
        endpoint_scope=model.endpoint_scope,
        secret_ref=model.secret_ref,
        capabilities=normalized_caps,
        parameters=effective_params,
    )
    version = ModelVersion(
        workspace_id=actor.workspace_id,
        project_id=model.project_id,
        model_id=model.id,
        version_number=_next_version_number(db, model.id),
        provider_type=model.provider_type,
        model_identifier=model.model_identifier,
        resolved_revision=revision,
        revision_pinned=revision_pinned,
        endpoint_url=normalized_url,
        endpoint_scope=model.endpoint_scope,
        secret_ref_set=model.secret_ref is not None,
        capabilities_json=normalized_caps,
        parameters_json=effective_params,
        config_hash=config_hash,
        created_by_user_id=actor.user_id,
    )
    db.add(version)
    db.flush()
    return version


def list_versions(
    db: Session,
    actor: Principal,
    model_id: uuid.UUID,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[ModelVersion], str | None]:
    from sqlalchemy import and_, or_

    model = get_model(db, actor, model_id)
    stmt = select(ModelVersion).where(
        ModelVersion.model_id == model.id, ModelVersion.workspace_id == actor.workspace_id
    )
    if cursor is not None:
        cursor_ts, cursor_id = decode_ts_cursor(cursor)
        stmt = stmt.where(
            or_(
                ModelVersion.created_at < cursor_ts,
                and_(ModelVersion.created_at == cursor_ts, ModelVersion.id < cursor_id),
            )
        )
    rows = list(db.scalars(stmt.order_by(ModelVersion.created_at.desc(), ModelVersion.id.desc()).limit(limit + 1)))
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_ts_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
    return items, next_cursor


def get_version(db: Session, actor: Principal, version_id: uuid.UUID) -> ModelVersion:
    version = db.scalar(
        select(ModelVersion).where(ModelVersion.id == version_id, ModelVersion.workspace_id == actor.workspace_id)
    )
    if version is None:
        raise not_found("model version")
    _require_project(db, actor, version.project_id)
    return version


def run_connection_test(
    db: Session,
    actor: Principal,
    model_id: uuid.UUID,
    settings: Settings,
    *,
    adapter_override: ModelAdapter | None = None,
) -> tuple[HealthcheckResult, bool, dict[str, Any]]:
    """Run connect-time egress checks and adapter healthcheck without leaking secrets (D-009, D-011)."""
    model = get_model(db, actor, model_id)
    if model.endpoint_url is not None and model.provider_type in ("ollama", "openai_compatible"):
        validate_endpoint_url(
            model.endpoint_url,
            endpoint_scope=cast(EndpointScope, model.endpoint_scope),
            allowlist=settings.egress_allowlist,
            resolve_dns=True,
        )

    adapter = adapter_override or make_adapter(model.provider_type)
    if adapter is None:
        return (
            HealthcheckResult(
                healthy=False,
                detail=f"Provider {model.provider_type!r} adapter is not available in this server runtime.",
            ),
            False,
            dict(model.capabilities_json),
        )

    secret_value = _resolve_secret_value(model.secret_ref)
    if model.secret_ref is not None and secret_value is None:
        return (
            HealthcheckResult(
                healthy=False,
                detail="Configured secret reference could not be resolved at runtime.",
            ),
            False,
            dict(model.capabilities_json),
        )

    cfg = ModelConfig(
        provider_type=cast(ProviderType, model.provider_type),
        model_identifier=model.model_identifier,
        endpoint_url=model.endpoint_url,
        endpoint_scope=cast(EndpointScope, model.endpoint_scope),
        secret_ref=model.secret_ref,
        extra_params=dict(model.default_parameters_json),
    )
    result = adapter.healthcheck(cfg)
    safe_detail = _redact_secret(result.detail, secret_value, model.secret_ref)
    _, pinned = compute_revision_pinning(model.model_identifier, result.resolved_revision)
    return (
        HealthcheckResult(
            healthy=result.healthy,
            detail=safe_detail,
            latency_ms=result.latency_ms,
            resolved_revision=result.resolved_revision,
        ),
        pinned,
        adapter.capabilities().model_dump(mode="json"),
    )
