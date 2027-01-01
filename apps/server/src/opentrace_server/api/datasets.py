"""Dataset import, immutable versioning, slice analytics, and JSONL export API (M2-05, D-004, D-022)."""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from opentrace_server.api.auth import NO_NUL
from opentrace_server.api.deps import Db, Principal, client_ip, require_scope
from opentrace_server.api.pagination import DEFAULT_LIMIT, Limit
from opentrace_server.db.models import Dataset, DatasetCase, DatasetVersion
from opentrace_server.errors import ApiError
from opentrace_server.services import datasets as dataset_svc
from opentrace_server.services.datasets import ALLOWED_UPLOAD_MEDIA_TYPES, DatasetFormat

router = APIRouter(tags=["datasets"])
Reader = Annotated[Principal, Depends(require_scope("read"))]
Writer = Annotated[Principal, Depends(require_scope("write"))]

_MULTIPART_OVERHEAD_BYTES = 65_536
_MAX_FORM_PART_BYTES = 32_768
_MAX_DATASET_BYTES_CAP = 50 * 1024 * 1024

_VERSION_REQUEST_BODY_OPENAPI = {
    "required": True,
    "content": {
        "application/json": {
            "schema": {
                "type": "object",
                "required": ["cases", "provenance"],
                "additionalProperties": False,
                "properties": {
                    "cases": {"type": "array", "items": {"type": "object"}, "minItems": 1},
                    "provenance": {"type": "object"},
                },
            }
        },
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["file", "provenance"],
                "additionalProperties": False,
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "provenance": {"type": "string"},
                    "format": {"type": "string", "enum": ["jsonl", "csv"]},
                },
            }
        },
    },
}


class DatasetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120, pattern=NO_NUL)
    slug: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=2000, pattern=NO_NUL)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped


class _DatasetVersionJsonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[Any] = Field(min_length=1)
    provenance: dict[str, Any]


class DatasetVersionOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    version_number: int
    case_count: int
    content_hash: str
    source_format: DatasetFormat
    provenance: dict[str, Any]
    slice_summary: dict[str, Any]
    created_at: datetime


class DatasetOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    slug: str
    description: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    latest_version: DatasetVersionOut | None = None


class DatasetListOut(BaseModel):
    items: list[DatasetOut]
    next_cursor: str | None = None


class DatasetVersionListOut(BaseModel):
    items: list[DatasetVersionOut]
    next_cursor: str | None = None


class DatasetCaseOut(BaseModel):
    id: uuid.UUID
    dataset_version_id: uuid.UUID
    position: int
    case_key: str
    case_hash: str
    language: str
    category: str
    tags: list[str]
    case: dict[str, Any]
    created_at: datetime


class DatasetCaseListOut(BaseModel):
    items: list[DatasetCaseOut]
    next_cursor: str | None = None


class SliceCountOut(BaseModel):
    value: str
    count: int


class DatasetSlicesOut(BaseModel):
    version_id: uuid.UUID
    total_cases: int
    languages: list[SliceCountOut]
    categories: list[SliceCountOut]
    tags: list[SliceCountOut]
    expected_behaviors: list[SliceCountOut]


def _version_out(row: DatasetVersion) -> DatasetVersionOut:
    return DatasetVersionOut(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        dataset_id=row.dataset_id,
        version_number=row.version_number,
        case_count=row.case_count,
        content_hash=row.content_hash,
        source_format=cast(DatasetFormat, row.source_format),
        provenance=row.provenance_json,
        slice_summary=row.slice_summary_json,
        created_at=row.created_at,
    )


def _dataset_out(row: Dataset, latest: DatasetVersion | None) -> DatasetOut:
    return DatasetOut(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        archived_at=row.archived_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        latest_version=_version_out(latest) if latest is not None else None,
    )


def _case_out(row: DatasetCase) -> DatasetCaseOut:
    return DatasetCaseOut(
        id=row.id,
        dataset_version_id=row.dataset_version_id,
        position=row.position,
        case_key=row.case_key,
        case_hash=row.case_hash,
        language=row.language,
        category=row.category,
        tags=list(row.tags_json),
        case=row.case_json,
        created_at=row.created_at,
    )


async def _bounded_stream(request: Request, max_total: int) -> AsyncGenerator[bytes, None]:
    seen = 0
    async for chunk in request.stream():
        seen += len(chunk)
        if seen > max_total:
            raise ApiError(413, "payload_too_large", "Uploaded dataset exceeds maximum size limit.")
        yield chunk


def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
    buf = bytearray()
    while chunk := upload.file.read(65_536):
        if len(buf) + len(chunk) > max_bytes:
            raise ApiError(413, "payload_too_large", "Uploaded dataset exceeds maximum size limit.")
        buf.extend(chunk)
    if not buf:
        raise ApiError(422, "invalid_dataset", "Uploaded dataset file is empty.")
    return bytes(buf)


def _detect_upload_format(
    filename: str | None, content_type: str | None, explicit: str | None
) -> Literal["jsonl", "csv"]:
    mime = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if mime not in ALLOWED_UPLOAD_MEDIA_TYPES:
        raise ApiError(422, "unsupported_media_type", f"Unsupported dataset upload media type {mime!r}.")
    ext = ""
    if filename:
        lowered = filename.strip().lower()
        if "." in lowered:
            ext = "." + lowered.rsplit(".", 1)[1]
    if ext and ext not in {".jsonl", ".ndjson", ".csv"}:
        raise ApiError(
            422, "unsupported_media_type", f"Unsupported dataset file extension {ext!r}; use .jsonl or .csv."
        )

    if explicit is not None:
        cleaned = explicit.strip().lower()
        if cleaned not in {"jsonl", "csv"}:
            raise ApiError(422, "validation_error", "Dataset format must be 'jsonl' or 'csv'.")
        return cast(Literal["jsonl", "csv"], cleaned)
    if ext == ".csv" or mime in {"text/csv", "application/csv"}:
        return "csv"
    return "jsonl"


@router.post("/projects/{project_id}/datasets", response_model=DatasetOut, status_code=201)
def create_dataset(project_id: uuid.UUID, body: DatasetCreate, request: Request, db: Db, actor: Writer) -> DatasetOut:
    row = dataset_svc.create_dataset(
        db,
        actor,
        project_id,
        name=body.name,
        slug=body.slug,
        description=body.description,
        request_ip=client_ip(request),
    )
    return _dataset_out(row, None)


@router.get("/projects/{project_id}/datasets", response_model=DatasetListOut)
def list_datasets(
    project_id: uuid.UUID,
    db: Db,
    actor: Reader,
    include_archived: Annotated[bool, Query()] = False,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> DatasetListOut:
    rows, next_cursor = dataset_svc.list_datasets(
        db, actor, project_id, include_archived=include_archived, limit=limit, cursor=cursor
    )
    return DatasetListOut(items=[_dataset_out(row, ver) for row, ver in rows], next_cursor=next_cursor)


@router.get("/datasets/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: uuid.UUID, db: Db, actor: Reader) -> DatasetOut:
    row = dataset_svc.get_dataset(db, actor, dataset_id)
    latest = dataset_svc.get_latest_version(db, row.id)
    return _dataset_out(row, latest)


@router.post("/datasets/{dataset_id}:archive", response_model=DatasetOut)
def archive_dataset(dataset_id: uuid.UUID, request: Request, db: Db, actor: Writer) -> DatasetOut:
    row = dataset_svc.archive_dataset(db, actor, dataset_id, request_ip=client_ip(request))
    latest = dataset_svc.get_latest_version(db, row.id)
    return _dataset_out(row, latest)


@router.post(
    "/datasets/{dataset_id}/versions",
    response_model=DatasetVersionOut,
    status_code=201,
    openapi_extra={"requestBody": _VERSION_REQUEST_BODY_OPENAPI},
)
async def create_dataset_version(
    dataset_id: uuid.UUID,
    request: Request,
    db: Db,
    actor: Writer,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    # Enforce auth and upload size cap before parsing payloads; remote URL fetching is never supported.
    max_bytes = min(int(request.app.state.settings.max_upload_bytes), _MAX_DATASET_BYTES_CAP)
    content_type = request.headers.get("content-type", "")
    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        try:
            declared_len = int(raw_len)
        except ValueError:
            raise ApiError(422, "validation_error", "Invalid Content-Length header.") from None
        if declared_len < 0:
            raise ApiError(422, "validation_error", "Invalid Content-Length header.")
        if declared_len > max_bytes + _MULTIPART_OVERHEAD_BYTES:
            raise ApiError(413, "payload_too_large", "Uploaded dataset exceeds maximum size limit.")

    mime = content_type.split(";", 1)[0].strip().lower()
    req_ip = client_ip(request)

    if mime == "application/json":
        buf = bytearray()
        async for chunk in _bounded_stream(request, max_bytes):
            buf.extend(chunk)
        try:
            raw_json = json.loads(bytes(buf).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(422, "validation_error", "Malformed JSON request body.") from None
        try:
            parsed_body = _DatasetVersionJsonIn.model_validate(raw_json)
        except ValidationError as exc:
            first_msg = exc.errors(include_input=False)[0].get("msg", "Invalid dataset import request.")
            raise ApiError(422, "validation_error", str(first_msg)) from None

        cases = dataset_svc.parse_api_cases(parsed_body.cases)
        digest = dataset_svc.digest_api_cases(parsed_body.cases)

        def _persist_json() -> tuple[DatasetVersion, bool]:
            return dataset_svc.create_version(
                db,
                actor,
                dataset_id,
                source_format="api",
                cases=cases,
                provenance=parsed_body.provenance,
                raw_digest=digest,
                idempotency_key=idempotency_key,
                request_ip=req_ip,
            )

        version, replayed = await run_in_threadpool(_persist_json)
        out = _version_out(version)
        return JSONResponse(status_code=200 if replayed else 201, content=out.model_dump(mode="json"))

    if mime == "multipart/form-data":
        parser = MultiPartParser(
            request.headers,
            _bounded_stream(request, max_bytes + _MULTIPART_OVERHEAD_BYTES),
            max_files=1,
            max_fields=8,
            max_part_size=_MAX_FORM_PART_BYTES,
        )
        try:
            form = await parser.parse()
        except MultiPartException:
            raise ApiError(422, "validation_error", "Malformed multipart upload.") from None

        try:
            unexpected_fields = sorted(set(form.keys()) - {"file", "provenance", "format"})
            if unexpected_fields:
                raise ApiError(422, "validation_error", f"Unsupported multipart field: {unexpected_fields[0]}.")
            raw_file = form.get("file")
            if not isinstance(raw_file, UploadFile):
                raise ApiError(422, "validation_error", "Missing required 'file' upload part.")
            raw_prov = form.get("provenance")
            if not isinstance(raw_prov, str):
                raise ApiError(422, "invalid_provenance", "Dataset provenance JSON metadata is required.")
            try:
                prov_obj = json.loads(raw_prov)
            except json.JSONDecodeError:
                raise ApiError(422, "invalid_provenance", "Dataset provenance field must be valid JSON.") from None
            raw_fmt = form.get("format")
            if raw_fmt is not None and not isinstance(raw_fmt, str):
                raise ApiError(422, "validation_error", "Field 'format' must be a string.")
            fmt = _detect_upload_format(raw_file.filename, raw_file.content_type, raw_fmt)

            def _persist_upload() -> tuple[DatasetVersion, bool]:
                from opentrace_core.hashing import bytes_hash

                raw_bytes = _read_bounded_upload(raw_file, max_bytes)
                cases = (
                    dataset_svc.parse_csv_bytes(raw_bytes) if fmt == "csv" else dataset_svc.parse_jsonl_bytes(raw_bytes)
                )
                return dataset_svc.create_version(
                    db,
                    actor,
                    dataset_id,
                    source_format=fmt,
                    cases=cases,
                    provenance=prov_obj,
                    raw_digest=bytes_hash(raw_bytes),
                    idempotency_key=idempotency_key,
                    request_ip=req_ip,
                )

            version, replayed = await run_in_threadpool(_persist_upload)
            out = _version_out(version)
            return JSONResponse(status_code=200 if replayed else 201, content=out.model_dump(mode="json"))
        finally:
            with contextlib.suppress(Exception):
                await form.close()

    raise ApiError(422, "unsupported_media_type", "Expected application/json or multipart/form-data request.")


@router.get("/datasets/{dataset_id}/versions", response_model=DatasetVersionListOut)
def list_dataset_versions(
    dataset_id: uuid.UUID,
    db: Db,
    actor: Reader,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> DatasetVersionListOut:
    rows, next_cursor = dataset_svc.list_versions(db, actor, dataset_id, limit=limit, cursor=cursor)
    return DatasetVersionListOut(items=[_version_out(row) for row in rows], next_cursor=next_cursor)


@router.get("/dataset-versions/{version_id}", response_model=DatasetVersionOut)
def get_dataset_version(version_id: uuid.UUID, db: Db, actor: Reader) -> DatasetVersionOut:
    return _version_out(dataset_svc.get_version(db, actor, version_id))


@router.get("/dataset-versions/{version_id}/cases", response_model=DatasetCaseListOut)
def list_dataset_cases(
    version_id: uuid.UUID,
    db: Db,
    actor: Reader,
    language: Annotated[str | None, Query(max_length=35, pattern=NO_NUL)] = None,
    category: Annotated[str | None, Query(max_length=128, pattern=NO_NUL)] = None,
    tag: Annotated[str | None, Query(max_length=64, pattern=NO_NUL)] = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> DatasetCaseListOut:
    rows, next_cursor = dataset_svc.list_cases(
        db, actor, version_id, language=language, category=category, tag=tag, limit=limit, cursor=cursor
    )
    return DatasetCaseListOut(items=[_case_out(row) for row in rows], next_cursor=next_cursor)


@router.get("/dataset-versions/{version_id}/slices", response_model=DatasetSlicesOut)
def get_dataset_slices(version_id: uuid.UUID, db: Db, actor: Reader) -> DatasetSlicesOut:
    version = dataset_svc.get_version(db, actor, version_id)
    summary = version.slice_summary_json
    return DatasetSlicesOut(
        version_id=version.id,
        total_cases=int(summary.get("total_cases", version.case_count)),
        languages=[SliceCountOut(value=str(k), count=int(v)) for k, v in dict(summary.get("languages", {})).items()],
        categories=[SliceCountOut(value=str(k), count=int(v)) for k, v in dict(summary.get("categories", {})).items()],
        tags=[SliceCountOut(value=str(k), count=int(v)) for k, v in dict(summary.get("tags", {})).items()],
        expected_behaviors=[
            SliceCountOut(value=str(k), count=int(v)) for k, v in dict(summary.get("expected_behaviors", {})).items()
        ],
    )


@router.get("/dataset-versions/{version_id}/export")
def export_dataset_version(version_id: uuid.UUID, request: Request, db: Db, actor: Reader) -> Response:
    version, payload = dataset_svc.export_version_jsonl(db, actor, version_id, request_ip=client_ip(request))
    return Response(
        content=payload,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="dataset-v{version.version_number}.jsonl"',
            "ETag": f'"{version.content_hash}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
