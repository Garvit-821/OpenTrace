"""Artifact upload, metadata, and authorized download endpoints (PRD §8.2, SEC-07, PRIV-07)."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncGenerator, Iterator
from datetime import datetime
from typing import Annotated, BinaryIO, Literal, cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel, ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.types import Receive, Scope, Send

from opentrace_server.api.deps import Principal, client_ip, get_db, require_scope
from opentrace_server.db.models import Artifact
from opentrace_server.errors import ApiError
from opentrace_server.services import artifacts, audit
from opentrace_server.storage import ArtifactStore

router = APIRouter(tags=["artifacts"])
Db = Annotated[Session, Depends(get_db)]
Reader = Annotated[Principal, Depends(require_scope("read"))]
Writer = Annotated[Principal, Depends(require_scope("write"))]

ArtifactKind = Literal["observation_content", "run_export", "dataset_export", "dataset_upload", "judge_evidence"]
_CHUNK_BYTES = 65_536
_MULTIPART_OVERHEAD_BYTES = 65_536
_MAX_FORM_PART_BYTES = 8_192

_UPLOAD_OPENAPI_BODY = {
    "required": True,
    "content": {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["file"],
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "project_id": {"type": ["string", "null"], "format": "uuid"},
                    "kind": {
                        "type": "string",
                        "enum": [
                            "observation_content",
                            "run_export",
                            "dataset_export",
                            "dataset_upload",
                            "judge_evidence",
                        ],
                        "default": "dataset_upload",
                    },
                    "media_type": {"type": ["string", "null"]},
                    "sensitive": {"type": "boolean", "default": False},
                    "expires_at": {"type": ["string", "null"], "format": "date-time"},
                },
            }
        }
    },
}


class _ArtifactUploadFields(BaseModel):
    project_id: uuid.UUID | None = None
    kind: ArtifactKind = "dataset_upload"
    media_type: str | None = None
    sensitive: bool = False
    expires_at: AwareDatetime | None = None


class ArtifactOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    kind: ArtifactKind
    media_type: str
    byte_size: int
    sha256: str
    sensitive: bool
    created_at: datetime
    expires_at: datetime | None
    download_url: str


def _out(artifact: Artifact) -> ArtifactOut:
    return ArtifactOut(
        id=artifact.id,
        workspace_id=artifact.workspace_id,
        project_id=artifact.project_id,
        kind=cast(ArtifactKind, artifact.kind),
        media_type=artifact.media_type,
        byte_size=artifact.byte_size,
        sha256=artifact.sha256,
        sensitive=artifact.sensitive,
        created_at=artifact.created_at,
        expires_at=artifact.expires_at,
        download_url=f"/api/v1/artifacts/{artifact.id}/content",
    )


def _store(request: Request) -> ArtifactStore:
    return request.app.state.storage  # type: ignore[no-any-return]


def _iter_upload(upload: UploadFile) -> Iterator[bytes]:
    while chunk := upload.file.read(_CHUNK_BYTES):
        yield chunk


def _iter_stream(fh: BinaryIO) -> Iterator[bytes]:
    try:
        while chunk := fh.read(_CHUNK_BYTES):
            yield chunk
    finally:
        fh.close()


class _ArtifactStreamResponse(StreamingResponse):
    """StreamingResponse that guarantees the underlying file handle closes on abort or disconnect."""

    def __init__(self, stream: BinaryIO, *, media_type: str, headers: dict[str, str]) -> None:
        self._fh = stream
        super().__init__(_iter_stream(stream), media_type=media_type, headers=headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._fh.close()


async def _bounded_multipart_stream(request: Request, max_total: int) -> AsyncGenerator[bytes, None]:
    seen = 0
    async for chunk in request.stream():
        seen += len(chunk)
        if seen > max_total:
            raise ApiError(413, "payload_too_large", "Artifact exceeds maximum upload size.")
        yield chunk


@router.post("/artifacts", status_code=201, openapi_extra={"requestBody": _UPLOAD_OPENAPI_BODY})
async def create_artifact(request: Request, db: Db, principal: Writer) -> ArtifactOut:
    # Auth runs before reading body; Content-Length & bounded stream prevent unbounded /tmp spooling.
    max_bytes = int(request.app.state.settings.max_upload_bytes)
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise ApiError(422, "validation_error", "Expected multipart/form-data request.")
    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        try:
            parsed_len = int(raw_len)
        except ValueError:
            raise ApiError(422, "validation_error", "Invalid Content-Length header.") from None
        if parsed_len < 0:
            raise ApiError(422, "validation_error", "Invalid Content-Length header.")
        if parsed_len > max_bytes + _MULTIPART_OVERHEAD_BYTES:
            raise ApiError(413, "payload_too_large", "Artifact exceeds maximum upload size.")

    parser = MultiPartParser(
        request.headers,
        _bounded_multipart_stream(request, max_bytes + _MULTIPART_OVERHEAD_BYTES),
        max_files=1,
        max_fields=10,
        max_part_size=_MAX_FORM_PART_BYTES,
    )
    try:
        form = await parser.parse()
    except MultiPartException:
        raise ApiError(422, "validation_error", "Malformed multipart upload.") from None

    try:
        raw_file = form.get("file")
        if not isinstance(raw_file, UploadFile):
            raise ApiError(422, "validation_error", "Missing required file part.")
        raw_fields: dict[str, str] = {}
        for key in ("project_id", "kind", "media_type", "sensitive", "expires_at"):
            val = form.get(key)
            if isinstance(val, str):
                raw_fields[key] = val
            elif val is not None:
                raise ApiError(422, "validation_error", f"Field {key} must be a string.")
        try:
            fields = _ArtifactUploadFields.model_validate(raw_fields)
        except ValidationError:
            raise ApiError(422, "validation_error", "Request validation failed.") from None

        resolved_media = (
            fields.media_type
            if fields.media_type is not None
            else (raw_file.content_type or "application/octet-stream")
        )
        store = _store(request)

        def _persist() -> ArtifactOut:
            artifact = artifacts.create_artifact(
                db,
                store,
                principal,
                project_id=fields.project_id,
                kind=fields.kind,
                media_type=resolved_media,
                media_type_from_header=fields.media_type is None,
                sensitive=fields.sensitive,
                chunks=_iter_upload(raw_file),
                max_bytes=max_bytes,
                expires_at=fields.expires_at,
            )
            try:
                db.commit()
            except BaseException:
                with contextlib.suppress(Exception):
                    store.delete(artifact.storage_key)
                raise
            return _out(artifact)

        return await run_in_threadpool(_persist)
    finally:
        await form.close()


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: uuid.UUID, db: Db, principal: Reader) -> ArtifactOut:
    return _out(artifacts.get_artifact(db, principal, artifact_id))


@router.get(
    "/artifacts/{artifact_id}/content",
    responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
)
def download_artifact(artifact_id: uuid.UUID, request: Request, db: Db, principal: Reader) -> StreamingResponse:
    artifact, stream = artifacts.open_artifact_content(db, _store(request), principal, artifact_id)
    try:
        audit.record(
            db,
            workspace_id=principal.workspace_id,
            action="artifact.download",
            actor_user_id=principal.user_id,
            actor_api_key_id=principal.api_key_id,
            project_id=artifact.project_id,
            resource_type="artifact",
            resource_id=artifact.id,
            metadata={"kind": artifact.kind, "sensitive": artifact.sensitive, "byte_size": artifact.byte_size},
            client_ip=client_ip(request),
        )
        # Commit audit and release FOR SHARE row locks/DB transaction before streaming begins.
        db.commit()
    except BaseException:
        stream.close()
        raise
    headers = {
        "Content-Length": str(artifact.byte_size),
        "Content-Disposition": "attachment",
        "X-Content-Type-Options": "nosniff",
        "ETag": f'"{artifact.sha256}"',
        "Cache-Control": "no-store",
    }
    return _ArtifactStreamResponse(stream, media_type=artifact.media_type, headers=headers)
