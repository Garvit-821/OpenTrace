"""Dataset validation (JSONL/CSV/API), immutable versioning, slices, and JSONL export (M2-05, D-004, D-022)."""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from opentrace_core.domain import (
    CanonicalCase,
    CaseValidationError,
    ChatMessage,
    case_content_hash,
    dataset_content_hash,
    validate_case,
)
from opentrace_core.hashing import bytes_hash, canonical_json, content_hash
from opentrace_server.api.deps import Principal, check_project_access
from opentrace_server.api.pagination import decode_ts_cursor, encode_ts_cursor
from opentrace_server.db.models import Dataset, DatasetCase, DatasetVersion, Project
from opentrace_server.errors import ApiError, not_found
from opentrace_server.services import audit, auth

DatasetFormat = Literal["jsonl", "csv", "api"]
MAX_VALIDATION_ERRORS = 50
MAX_CASES_PER_VERSION = 10_000
MAX_CSV_CELL_CHARS = 64_000

ALLOWED_UPLOAD_MEDIA_TYPES = frozenset(
    {
        "application/x-ndjson",
        "application/ndjson",
        "application/jsonl",
        "application/json",
        "text/plain",
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",
        "application/octet-stream",
    }
)

_CSV_KNOWN_COLUMNS = frozenset(
    {
        "case_id",
        "prompt",
        "system",
        "input_json",
        "output_schema",
        "expected_behavior",
        "language",
        "category",
        "tags",
        "reference_output",
        "metadata_json",
    }
)


@dataclass(frozen=True)
class DatasetRowError:
    line: int
    column: int | None
    field: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "column": self.column,
            "field": self.field,
            "message": self.message,
        }


def validate_provenance(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Enforce mandatory author and license note provenance metadata (METH-03, M2-05)."""
    if not isinstance(raw, dict):
        raise ApiError(422, "invalid_provenance", "Dataset provenance metadata is required.")
    author_raw = raw.get("author")
    license_raw = raw.get("license") if raw.get("license") is not None else raw.get("license_note")
    if not isinstance(author_raw, str) or not author_raw.strip():
        raise ApiError(422, "invalid_provenance", "Provenance requires a non-empty 'author'.")
    if not isinstance(license_raw, str) or not license_raw.strip():
        raise ApiError(422, "invalid_provenance", "Provenance requires a non-empty 'license' note.")
    author = author_raw.strip()
    license_note = license_raw.strip()
    if len(author) > 200 or len(license_note) > 500:
        raise ApiError(422, "invalid_provenance", "Provenance field exceeds maximum length.")

    out: dict[str, Any] = {"author": author, "license": license_note}
    for key in ("source", "review_status", "notes"):
        val = raw.get(key)
        if val is not None:
            if not isinstance(val, str) or "\x00" in val:
                raise ApiError(422, "invalid_provenance", f"Provenance field {key!r} must be a clean string.")
            out[key] = val.strip()[:500]
    return out


def _validation_errors_from_exc(
    line: int, exc: CaseValidationError, *, column: int | None = None
) -> list[DatasetRowError]:
    out: list[DatasetRowError] = []
    for problem in exc.problems:
        field = ".".join(problem.loc) if problem.loc else "case"
        out.append(DatasetRowError(line=line, column=column, field=field, message=problem.message))
    return out or [DatasetRowError(line=line, column=column, field="case", message="Invalid case object.")]


def _normalize_raw_mapping(raw: dict[str, Any], *, line: int, default_column: int | None = None) -> CanonicalCase:
    if "input" in raw:
        return validate_case(raw)

    prompt = raw.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    messages: list[dict[str, str]] = []
    system_prompt = raw.get("system")
    if system_prompt is not None:
        if not isinstance(system_prompt, str):
            raise ValueError("system must be a string")
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    case_input: dict[str, Any] = {"messages": [ChatMessage.model_validate(m).model_dump() for m in messages]}
    if raw.get("output_schema") is not None:
        case_input["output_schema"] = raw["output_schema"]

    case_id = raw.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        case_id = f"case-{line}"

    candidate: dict[str, Any] = {
        "case_id": case_id,
        "input": case_input,
        "expected_behavior": raw.get("expected_behavior") or "should_answer",
        "language": raw.get("language") or "en",
        "category": raw.get("category") or "general",
        "tags": raw.get("tags") or [],
    }
    if "reference_output" in raw and raw["reference_output"] is not None:
        candidate["reference_output"] = raw["reference_output"]
    if "metadata" in raw and raw["metadata"] is not None:
        candidate["metadata"] = raw["metadata"]
    allowed_compact = {
        "case_id",
        "prompt",
        "system",
        "output_schema",
        "expected_behavior",
        "language",
        "category",
        "tags",
        "reference_output",
        "metadata",
    }
    unexpected = sorted(set(raw) - allowed_compact)
    if unexpected:
        raise ValueError(f"unexpected field(s): {', '.join(unexpected[:5])}")
    _ = default_column
    return validate_case(candidate)


def _finalize_cases_or_raise(cases: list[CanonicalCase], errors: list[DatasetRowError]) -> list[CanonicalCase]:
    if errors:
        raise ApiError(
            422,
            "invalid_dataset",
            f"Dataset import failed validation with {len(errors)} error(s).",
            details={"errors": [e.to_dict() for e in errors[:MAX_VALIDATION_ERRORS]]},
        )
    if not cases:
        raise ApiError(
            422,
            "invalid_dataset",
            "Dataset contains no cases.",
            details={
                "errors": [
                    DatasetRowError(line=1, column=1, field="cases", message="At least one case is required.").to_dict()
                ]
            },
        )
    if len(cases) > MAX_CASES_PER_VERSION:
        raise ApiError(
            413, "payload_too_large", f"Dataset exceeds maximum of {MAX_CASES_PER_VERSION} cases per version."
        )
    return cases


def parse_jsonl_bytes(data: bytes) -> list[CanonicalCase]:
    """Parse JSONL bytes into canonical cases, returning structured line/column errors on any failure."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ApiError(
            422,
            "invalid_dataset",
            "Uploaded JSONL file must be valid UTF-8.",
            details={
                "errors": [
                    DatasetRowError(
                        line=1, column=exc.start + 1, field="file", message="Invalid UTF-8 byte sequence."
                    ).to_dict()
                ]
            },
        ) from None

    cases: list[CanonicalCase] = []
    errors: list[DatasetRowError] = []
    seen_ids: set[str] = set()

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if len(errors) >= MAX_VALIDATION_ERRORS:
            break
        if not raw_line.strip():
            continue
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            errors.append(DatasetRowError(line=line_no, column=exc.colno, field="json", message=exc.msg))
            continue
        if not isinstance(obj, dict):
            errors.append(
                DatasetRowError(line=line_no, column=1, field="case", message="Each JSONL line must be a JSON object.")
            )
            continue
        try:
            case = _normalize_raw_mapping(obj, line=line_no)
        except CaseValidationError as exc:
            errors.extend(_validation_errors_from_exc(line_no, exc, column=1))
            continue
        except ValueError as exc:
            errors.append(DatasetRowError(line=line_no, column=1, field="prompt", message=str(exc)))
            continue

        if case.case_id in seen_ids:
            errors.append(
                DatasetRowError(line=line_no, column=1, field="case_id", message=f"Duplicate case_id {case.case_id!r}.")
            )
            continue
        seen_ids.add(case.case_id)
        cases.append(case)

    return _finalize_cases_or_raise(cases, errors)


def _parse_csv_tags(raw: str) -> list[str]:
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        parsed = json.loads(stripped)
        if not isinstance(parsed, list) or any(not isinstance(t, str) for t in parsed):
            raise ValueError("tags JSON array must contain strings")
        return parsed
    sep = ";" if ";" in stripped else ","
    return [part.strip() for part in stripped.split(sep) if part.strip()]


def parse_csv_bytes(data: bytes) -> list[CanonicalCase]:
    """Parse CSV bytes into canonical cases with 1-based physical line and column error reporting."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ApiError(
            422,
            "invalid_dataset",
            "Uploaded CSV file must be valid UTF-8.",
            details={
                "errors": [
                    DatasetRowError(
                        line=1, column=exc.start + 1, field="file", message="Invalid UTF-8 byte sequence."
                    ).to_dict()
                ]
            },
        ) from None

    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        return _finalize_cases_or_raise([], [])

    cleaned_header = [col.strip() for col in header]
    errors: list[DatasetRowError] = []
    seen_cols: set[str] = set()
    col_index: dict[str, int] = {}

    for idx, col in enumerate(cleaned_header, start=1):
        if not col:
            errors.append(DatasetRowError(line=1, column=idx, field="header", message="Empty CSV column name."))
        elif col in seen_cols:
            errors.append(DatasetRowError(line=1, column=idx, field=col, message=f"Duplicate CSV column {col!r}."))
        elif col not in _CSV_KNOWN_COLUMNS:
            errors.append(DatasetRowError(line=1, column=idx, field=col, message=f"Unknown CSV column {col!r}."))
        else:
            seen_cols.add(col)
            col_index[col] = idx

    if "prompt" not in col_index and "input_json" not in col_index:
        errors.append(
            DatasetRowError(
                line=1, column=1, field="prompt", message="CSV header must include a 'prompt' or 'input_json' column."
            )
        )
    if errors:
        return _finalize_cases_or_raise([], errors)

    cases: list[CanonicalCase] = []
    seen_ids: set[str] = set()

    for line_no, row in enumerate(reader, start=2):
        if len(errors) >= MAX_VALIDATION_ERRORS:
            break
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) != len(cleaned_header):
            errors.append(
                DatasetRowError(
                    line=line_no,
                    column=min(len(row), len(cleaned_header)) + 1,
                    field="row",
                    message=f"Expected {len(cleaned_header)} columns, got {len(row)}.",
                )
            )
            continue

        row_map: dict[str, str] = {}
        too_long = False
        for name, cidx in col_index.items():
            cell = row[cidx - 1]
            if len(cell) > MAX_CSV_CELL_CHARS:
                errors.append(
                    DatasetRowError(
                        line=line_no, column=cidx, field=name, message="CSV cell exceeds maximum character limit."
                    )
                )
                too_long = True
                break
            row_map[name] = cell
        if too_long:
            continue

        payload: dict[str, Any] = {}
        case_id_val = row_map.get("case_id", "").strip()
        if "case_id" in col_index and not case_id_val:
            errors.append(
                DatasetRowError(
                    line=line_no, column=col_index["case_id"], field="case_id", message="case_id must not be blank."
                )
            )
            continue
        if case_id_val:
            payload["case_id"] = case_id_val

        row_err = False
        if "input_json" in col_index and row_map.get("input_json", "").strip():
            try:
                parsed_input = json.loads(row_map["input_json"])
                if not isinstance(parsed_input, dict):
                    raise ValueError("input_json must decode to a JSON object")
                payload["input"] = parsed_input
            except Exception as exc:
                errors.append(
                    DatasetRowError(
                        line=line_no,
                        column=col_index["input_json"],
                        field="input_json",
                        message=f"Invalid JSON ({exc}).",
                    )
                )
                row_err = True
        else:
            prompt_val = row_map.get("prompt", "")
            if not prompt_val.strip():
                errors.append(
                    DatasetRowError(
                        line=line_no,
                        column=col_index.get("prompt", 1),
                        field="prompt",
                        message="prompt must not be empty.",
                    )
                )
                row_err = True
            else:
                payload["prompt"] = prompt_val
                if "system" in col_index and row_map.get("system", "").strip():
                    payload["system"] = row_map["system"]

        if "output_schema" in col_index and row_map.get("output_schema", "").strip():
            try:
                parsed_schema = json.loads(row_map["output_schema"])
                if not isinstance(parsed_schema, dict):
                    raise ValueError("output_schema must decode to a JSON object")
                if "input" in payload:
                    payload["input"]["output_schema"] = parsed_schema
                else:
                    payload["output_schema"] = parsed_schema
            except Exception as exc:
                errors.append(
                    DatasetRowError(
                        line=line_no,
                        column=col_index["output_schema"],
                        field="output_schema",
                        message=f"Invalid JSON ({exc}).",
                    )
                )
                row_err = True

        if "tags" in col_index and row_map.get("tags", "").strip():
            try:
                payload["tags"] = _parse_csv_tags(row_map["tags"])
            except Exception as exc:
                errors.append(DatasetRowError(line=line_no, column=col_index["tags"], field="tags", message=str(exc)))
                row_err = True

        if "metadata_json" in col_index and row_map.get("metadata_json", "").strip():
            try:
                parsed_meta = json.loads(row_map["metadata_json"])
                if not isinstance(parsed_meta, dict):
                    raise ValueError("metadata_json must decode to a JSON object")
                payload["metadata"] = parsed_meta
            except Exception as exc:
                errors.append(
                    DatasetRowError(
                        line=line_no,
                        column=col_index["metadata_json"],
                        field="metadata_json",
                        message=f"Invalid JSON ({exc}).",
                    )
                )
                row_err = True

        if "reference_output" in col_index and row_map.get("reference_output", "").strip():
            raw_ref = row_map["reference_output"].strip()
            if raw_ref.startswith("{") or raw_ref.startswith("["):
                try:
                    payload["reference_output"] = json.loads(raw_ref)
                except json.JSONDecodeError:
                    payload["reference_output"] = row_map["reference_output"]
            else:
                payload["reference_output"] = row_map["reference_output"]

        for simple in ("expected_behavior", "language", "category"):
            if simple in col_index and row_map.get(simple, "").strip():
                payload[simple] = row_map[simple].strip()

        if row_err:
            continue

        try:
            case = _normalize_raw_mapping(payload, line=line_no)
        except CaseValidationError as exc:
            for prob in exc.problems:
                field = ".".join(prob.loc) if prob.loc else "case"
                top = field.split(".", 1)[0]
                errors.append(
                    DatasetRowError(line=line_no, column=col_index.get(top), field=field, message=prob.message)
                )
            continue
        except ValueError as exc:
            errors.append(DatasetRowError(line=line_no, column=1, field="case", message=str(exc)))
            continue

        if case.case_id in seen_ids:
            errors.append(
                DatasetRowError(
                    line=line_no,
                    column=col_index.get("case_id", 1),
                    field="case_id",
                    message=f"Duplicate case_id {case.case_id!r}.",
                )
            )
            continue
        seen_ids.add(case.case_id)
        cases.append(case)

    return _finalize_cases_or_raise(cases, errors)


def parse_api_cases(raw_cases: Sequence[Any]) -> list[CanonicalCase]:
    """Validate structured API `cases` list with 1-based item line reporting."""
    cases: list[CanonicalCase] = []
    errors: list[DatasetRowError] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_cases, start=1):
        if len(errors) >= MAX_VALIDATION_ERRORS:
            break
        if not isinstance(item, dict):
            errors.append(DatasetRowError(line=idx, column=1, field="case", message="Each item must be a JSON object."))
            continue
        try:
            case = _normalize_raw_mapping(item, line=idx)
        except CaseValidationError as exc:
            errors.extend(_validation_errors_from_exc(idx, exc, column=1))
            continue
        except ValueError as exc:
            errors.append(DatasetRowError(line=idx, column=1, field="prompt", message=str(exc)))
            continue
        if case.case_id in seen_ids:
            errors.append(
                DatasetRowError(line=idx, column=1, field="case_id", message=f"Duplicate case_id {case.case_id!r}.")
            )
            continue
        seen_ids.add(case.case_id)
        cases.append(case)
    return _finalize_cases_or_raise(cases, errors)


def summarize_slices(cases: Sequence[CanonicalCase]) -> dict[str, Any]:
    """Compute language, category, tag, and expected_behavior distribution counts."""
    languages: Counter[str] = Counter()
    categories: Counter[str] = Counter()
    tags: Counter[str] = Counter()
    expected_behaviors: Counter[str] = Counter()

    for case in cases:
        languages[case.language] += 1
        categories[case.category] += 1
        expected_behaviors[case.expected_behavior] += 1
        for tag in case.tags:
            tags[tag] += 1

    return {
        "total_cases": len(cases),
        "languages": dict(sorted(languages.items())),
        "categories": dict(sorted(categories.items())),
        "tags": dict(sorted(tags.items())),
        "expected_behaviors": dict(sorted(expected_behaviors.items())),
    }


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


def get_dataset(db: Session, actor: Principal, dataset_id: uuid.UUID, *, for_update: bool = False) -> Dataset:
    stmt = select(Dataset).where(Dataset.id == dataset_id, Dataset.workspace_id == actor.workspace_id)
    if for_update:
        stmt = stmt.with_for_update()
    dataset = db.scalar(stmt)
    if dataset is None:
        raise not_found("dataset")
    _require_project(db, actor, dataset.project_id)
    return dataset


def get_latest_version(db: Session, dataset_id: uuid.UUID) -> DatasetVersion | None:
    return db.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id)
        .order_by(DatasetVersion.version_number.desc())
        .limit(1)
    )


def create_dataset(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    name: str,
    slug: str | None,
    description: str | None,
    request_ip: str | None = None,
) -> Dataset:
    _require_project(db, actor, project_id)
    resolved_slug = slug if slug is not None else auth.slugify(name, fallback="dataset")
    dataset = Dataset(
        workspace_id=actor.workspace_id,
        project_id=project_id,
        name=name,
        slug=resolved_slug,
        description=description,
        created_by_user_id=actor.user_id,
    )
    try:
        with db.begin_nested():
            db.add(dataset)
            db.flush()
    except IntegrityError:
        raise ApiError(409, "slug_taken", "A dataset with this slug already exists in this project.") from None
    audit.record(
        db,
        workspace_id=actor.workspace_id,
        action="dataset.create",
        actor_user_id=actor.user_id,
        actor_api_key_id=actor.api_key_id,
        project_id=project_id,
        resource_type="dataset",
        resource_id=dataset.id,
        metadata={"slug": dataset.slug},
        client_ip=request_ip,
    )
    db.flush()
    return dataset


def list_datasets(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    include_archived: bool = False,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[tuple[Dataset, DatasetVersion | None]], str | None]:
    _require_project(db, actor, project_id)
    stmt = select(Dataset).where(Dataset.project_id == project_id, Dataset.workspace_id == actor.workspace_id)
    if not include_archived:
        stmt = stmt.where(Dataset.archived_at.is_(None))
    if cursor is not None:
        cursor_ts, cursor_id = decode_ts_cursor(cursor)
        stmt = stmt.where(
            or_(Dataset.created_at < cursor_ts, and_(Dataset.created_at == cursor_ts, Dataset.id < cursor_id))
        )
    rows = list(db.scalars(stmt.order_by(Dataset.created_at.desc(), Dataset.id.desc()).limit(limit + 1)))
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_ts_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
    return [(row, get_latest_version(db, row.id)) for row in items], next_cursor


def archive_dataset(db: Session, actor: Principal, dataset_id: uuid.UUID, *, request_ip: str | None = None) -> Dataset:
    dataset = get_dataset(db, actor, dataset_id, for_update=True)
    if dataset.archived_at is None:
        dataset.archived_at = datetime.now(UTC)
        audit.record(
            db,
            workspace_id=actor.workspace_id,
            action="dataset.archive",
            actor_user_id=actor.user_id,
            actor_api_key_id=actor.api_key_id,
            project_id=dataset.project_id,
            resource_type="dataset",
            resource_id=dataset.id,
            metadata={"slug": dataset.slug},
            client_ip=request_ip,
        )
        db.flush()
    return dataset


def create_version(
    db: Session,
    actor: Principal,
    dataset_id: uuid.UUID,
    *,
    source_format: DatasetFormat,
    cases: Sequence[CanonicalCase],
    provenance: dict[str, Any] | None,
    raw_digest: str,
    idempotency_key: str | None = None,
    request_ip: str | None = None,
) -> tuple[DatasetVersion, bool]:
    """Persist an immutable DatasetVersion + DatasetCase rows, enforcing D-022 idempotency."""
    clean_provenance = validate_provenance(provenance)
    clean_key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
    if clean_key is not None and len(clean_key) > 128:
        raise ApiError(422, "validation_error", "Idempotency-Key must not exceed 128 characters.")

    dataset = get_dataset(db, actor, dataset_id, for_update=True)
    if dataset.archived_at is not None:
        raise ApiError(409, "dataset_archived", "Cannot add versions to an archived dataset.")

    req_hash = content_hash(
        {
            "dataset_id": str(dataset.id),
            "source_format": source_format,
            "provenance": clean_provenance,
            "raw_digest": raw_digest,
        }
    )

    if clean_key is not None:
        existing = db.scalar(
            select(DatasetVersion).where(
                DatasetVersion.dataset_id == dataset.id,
                DatasetVersion.idempotency_key == clean_key,
            )
        )
        if existing is not None:
            if existing.request_hash != req_hash:
                raise ApiError(
                    409,
                    "idempotency_conflict",
                    "Idempotency-Key was previously used with a different dataset import payload.",
                )
            return existing, True

    digest = dataset_content_hash(cases)
    slices = summarize_slices(cases)
    max_ver = db.scalar(select(func.max(DatasetVersion.version_number)).where(DatasetVersion.dataset_id == dataset.id))
    next_ver = int(max_ver or 0) + 1

    version = DatasetVersion(
        workspace_id=actor.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_number=next_ver,
        case_count=len(cases),
        content_hash=digest,
        source_format=source_format,
        provenance_json=clean_provenance,
        slice_summary_json=slices,
        idempotency_key=clean_key,
        request_hash=req_hash,
        created_by_user_id=actor.user_id,
    )
    db.add(version)
    db.flush()

    case_rows = [
        DatasetCase(
            workspace_id=actor.workspace_id,
            project_id=dataset.project_id,
            dataset_version_id=version.id,
            position=pos,
            case_key=case.case_id,
            case_hash=case_content_hash(case),
            language=case.language,
            category=case.category,
            tags_json=list(case.tags),
            case_json=case.to_canonical_dict(),
        )
        for pos, case in enumerate(cases)
    ]
    db.add_all(case_rows)
    audit.record(
        db,
        workspace_id=actor.workspace_id,
        action="dataset.version_create",
        actor_user_id=actor.user_id,
        actor_api_key_id=actor.api_key_id,
        project_id=dataset.project_id,
        resource_type="dataset_version",
        resource_id=version.id,
        metadata={"dataset_id": str(dataset.id), "version_number": next_ver, "case_count": len(cases)},
        client_ip=request_ip,
    )
    db.flush()
    return version, False


def get_version(db: Session, actor: Principal, version_id: uuid.UUID) -> DatasetVersion:
    version = db.scalar(
        select(DatasetVersion).where(DatasetVersion.id == version_id, DatasetVersion.workspace_id == actor.workspace_id)
    )
    if version is None:
        raise not_found("dataset version")
    _require_project(db, actor, version.project_id)
    return version


def list_versions(
    db: Session,
    actor: Principal,
    dataset_id: uuid.UUID,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[DatasetVersion], str | None]:
    dataset = get_dataset(db, actor, dataset_id)
    stmt = select(DatasetVersion).where(
        DatasetVersion.dataset_id == dataset.id, DatasetVersion.workspace_id == actor.workspace_id
    )
    if cursor is not None:
        cursor_ts, cursor_id = decode_ts_cursor(cursor)
        stmt = stmt.where(
            or_(
                DatasetVersion.created_at < cursor_ts,
                and_(DatasetVersion.created_at == cursor_ts, DatasetVersion.id < cursor_id),
            )
        )
    rows = list(db.scalars(stmt.order_by(DatasetVersion.created_at.desc(), DatasetVersion.id.desc()).limit(limit + 1)))
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_ts_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
    return items, next_cursor


def _encode_pos_cursor(position: int, item_id: uuid.UUID) -> str:
    payload = json.dumps({"pos": position, "id": str(item_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def _decode_pos_cursor(cursor: str) -> tuple[int, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or set(data) != {"pos", "id"}:
            raise ValueError("shape")
        pos = data["pos"]
        if not isinstance(pos, int) or isinstance(pos, bool) or pos < 0:
            raise ValueError("pos")
        return pos, uuid.UUID(str(data["id"]))
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
        raise ApiError(422, "invalid_cursor", "Invalid pagination cursor.") from None


def list_cases(
    db: Session,
    actor: Principal,
    version_id: uuid.UUID,
    *,
    language: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[DatasetCase], str | None]:
    version = get_version(db, actor, version_id)
    stmt = select(DatasetCase).where(
        DatasetCase.dataset_version_id == version.id, DatasetCase.workspace_id == actor.workspace_id
    )
    if language is not None:
        stmt = stmt.where(DatasetCase.language == language)
    if category is not None:
        stmt = stmt.where(DatasetCase.category == category)
    if tag is not None:
        stmt = stmt.where(DatasetCase.tags_json.contains([tag]))
    if cursor is not None:
        pos, cid = _decode_pos_cursor(cursor)
        stmt = stmt.where(or_(DatasetCase.position > pos, and_(DatasetCase.position == pos, DatasetCase.id > cid)))
    rows = list(db.scalars(stmt.order_by(DatasetCase.position.asc(), DatasetCase.id.asc()).limit(limit + 1)))
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = _encode_pos_cursor(items[-1].position, items[-1].id) if has_more and items else None
    return items, next_cursor


def export_version_jsonl(
    db: Session,
    actor: Principal,
    version_id: uuid.UUID,
    *,
    request_ip: str | None = None,
) -> tuple[DatasetVersion, bytes]:
    """Export all cases of an immutable DatasetVersion as canonical JSONL and audit `export.dataset`."""
    version = get_version(db, actor, version_id)
    rows = db.scalars(
        select(DatasetCase)
        .where(DatasetCase.dataset_version_id == version.id, DatasetCase.workspace_id == actor.workspace_id)
        .order_by(DatasetCase.position.asc(), DatasetCase.id.asc())
    ).all()
    lines = [canonical_json(row.case_json) + "\n" for row in rows]
    payload = "".join(lines).encode("utf-8")
    audit.record(
        db,
        workspace_id=actor.workspace_id,
        action="export.dataset",
        actor_user_id=actor.user_id,
        actor_api_key_id=actor.api_key_id,
        project_id=version.project_id,
        resource_type="dataset_version",
        resource_id=version.id,
        metadata={
            "dataset_id": str(version.dataset_id),
            "version_number": version.version_number,
            "case_count": len(rows),
        },
        client_ip=request_ip,
    )
    db.flush()
    return version, payload


def digest_api_cases(raw_cases: Sequence[dict[str, Any]]) -> str:
    return bytes_hash(canonical_json(list(raw_cases)).encode("utf-8"))
