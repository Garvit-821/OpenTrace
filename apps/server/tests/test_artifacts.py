import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from opentrace_server.security import passwords
from opentrace_server.storage import (
    ArtifactNotFoundError,
    LocalArtifactStore,
    PayloadTooLargeError,
    UnsafeStorageKeyError,
    safe_storage_key,
    validate_storage_key,
)

PW = "another long password"


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "../secret",
        "ws/../secret",
        "/abs/path",
        "trailing/",
        "a//b",
        "a\\b",
        "a\x00b",
        ".",
        "UpperCase/key",
        "seg/" * 9 + "leaf",
        "a" * 257,
    ],
)
def test_storage_key_rejects_traversal_and_unsafe_paths(tmp_path: Path, bad_key: str) -> None:
    store = LocalArtifactStore(tmp_path)
    with pytest.raises(UnsafeStorageKeyError):
        validate_storage_key(bad_key)
    for call in (
        lambda: store.put(bad_key, b"x"),
        lambda: store.put_stream(bad_key, [b"x"]),
        lambda: store.open(bad_key),
        lambda: store.get(bad_key),
        lambda: store.delete(bad_key),
        lambda: store.exists(bad_key),
    ):
        with pytest.raises(UnsafeStorageKeyError):
            call()


def test_local_store_atomic_write_symlinks_and_directory_open(tmp_path: Path) -> None:
    root = tmp_path / "store"
    store = LocalArtifactStore(root)
    ws, proj, aid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    key = safe_storage_key(ws, proj, aid, "run_export")
    assert key == f"{ws}/{proj}/run_export/{aid}"

    payload = b"hello artifact bytes\n" * 500
    stored = store.put(key, payload)
    assert stored.byte_size == len(payload)
    assert stored.sha256 == f"sha256:{hashlib.sha256(payload).hexdigest()}"
    assert store.exists(key) is True
    assert store.get(key) == payload

    # Opening a directory key raises ArtifactNotFoundError, not IsADirectoryError.
    with pytest.raises(ArtifactNotFoundError):
        store.open(f"{ws}/{proj}/run_export")

    # Interrupted stream leaves no partial file or temp artifacts behind.
    bad_key = safe_storage_key(ws, proj, uuid.uuid4(), "dataset_upload")

    def failing_chunks():
        yield b"first"
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        store.put_stream(bad_key, failing_chunks())
    assert store.exists(bad_key) is False
    assert not list((root / str(ws) / str(proj) / "dataset_upload").glob(".tmp-*"))

    # Exceeding max_bytes aborts without leaving partial files.
    with pytest.raises(PayloadTooLargeError):
        store.put_stream(bad_key, [b"1234", b"5678"], max_bytes=5)
    assert store.exists(bad_key) is False

    # Existing and dangling leaf symlinks are rejected across all store operations.
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    for target in (outside, tmp_path / "missing_target"):
        sym_key = safe_storage_key(ws, proj, uuid.uuid4(), "dataset_upload")
        sym_path = root / sym_key
        sym_path.parent.mkdir(parents=True, exist_ok=True)
        sym_path.symlink_to(target)
        for call in (
            lambda k=sym_key: store.open(k),
            lambda k=sym_key: store.get(k),
            lambda k=sym_key: store.put(k, b"overwrite"),
            lambda k=sym_key: store.put_stream(k, [b"x"]),
            lambda k=sym_key: store.exists(k),
            lambda k=sym_key: store.delete(k),
        ):
            with pytest.raises(UnsafeStorageKeyError):
                call()

    # Intermediate dangling directory symlink and symlinked root are rejected.
    mid_link = root / str(ws) / "dangling-proj"
    mid_link.symlink_to(root / "nonexistent-dir")
    mid_key = f"{ws}/dangling-proj/run_export/{uuid.uuid4()}"
    with pytest.raises(UnsafeStorageKeyError):
        store.put(mid_key, b"x")
    with pytest.raises(UnsafeStorageKeyError):
        store.open(mid_key)

    sym_root = tmp_path / "sym-root"
    sym_root.symlink_to(tmp_path / "missing-root")
    with pytest.raises(UnsafeStorageKeyError):
        LocalArtifactStore(sym_root).put(key, b"x")

    assert store.delete(key) is True
    assert store.delete(key) is False
    with pytest.raises(ArtifactNotFoundError):
        store.open(key)


def add_member(owner: TestClient, email: str, role: str) -> dict:
    resp = owner.post("/api/v1/members", json={"email": email, "password": PW, "role": role})
    assert resp.status_code == 201, resp.text
    return resp.json()


def second_workspace(db: Engine, email: str = "other@example.com") -> None:
    ws, user = uuid.uuid4(), uuid.uuid4()
    with db.begin() as conn:
        conn.execute(text("INSERT INTO workspaces (id, name, slug) VALUES (:i, 'Other', 'other')"), {"i": ws})
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:i, :e, :h)"),
            {"i": user, "e": email, "h": passwords.hash_password(PW)},
        )
        conn.execute(
            text("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (:w, :u, 'owner')"),
            {"w": ws, "u": user},
        )


@pytest.mark.integration
def test_artifact_upload_metadata_download_empty_and_concurrent(owner: TestClient, db: Engine) -> None:
    proj = owner.post("/api/v1/projects", json={"name": "P1"}).json()
    content = b'{"prompt": "hi", "expected": "hello"}\n'
    resp = owner.post(
        "/api/v1/artifacts",
        data={"project_id": proj["id"], "kind": "dataset_upload", "media_type": "application/x-ndjson"},
        files={"file": ("../../etc/passwd", content, "application/x-ndjson")},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert "storage_key" not in body
    assert body["byte_size"] == len(content)
    assert body["sha256"] == f"sha256:{hashlib.sha256(content).hexdigest()}"
    assert body["media_type"] == "application/x-ndjson"
    assert body["download_url"] == f"/api/v1/artifacts/{body['id']}/content"

    # Stored key on disk never incorporates the client filename "../../etc/passwd".
    with db.connect() as conn:
        storage_key = conn.execute(
            text("SELECT storage_key FROM artifacts WHERE id = :i"), {"i": uuid.UUID(body["id"])}
        ).scalar_one()
    assert "passwd" not in storage_key
    assert ".." not in storage_key

    meta = owner.get(f"/api/v1/artifacts/{body['id']}")
    assert meta.status_code == 200
    assert meta.json() == body

    dl = owner.get(body["download_url"])
    assert dl.status_code == 200
    assert dl.content == content
    assert dl.headers["content-type"] == "application/x-ndjson"
    assert dl.headers["content-length"] == str(len(content))
    assert dl.headers["content-disposition"] == "attachment"
    assert dl.headers["cache-control"] == "no-store"
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert dl.headers["etag"] == f'"{body["sha256"]}"'

    # Empty 0-byte upload and file header MIME parameter stripping succeed.
    empty = owner.post(
        "/api/v1/artifacts",
        data={"project_id": proj["id"], "kind": "dataset_upload"},
        files={"file": ("empty.txt", b"", "text/plain; charset=utf-8")},
    )
    assert empty.status_code == 201
    assert empty.json()["byte_size"] == 0
    assert empty.json()["media_type"] == "text/plain"
    assert owner.get(empty.json()["download_url"]).content == b""

    # Concurrent uploads produce distinct stored objects.
    def upload(i: int) -> int:
        return owner.post(
            "/api/v1/artifacts",
            data={"project_id": proj["id"], "kind": "run_export"},
            files={"file": (f"{i}.json", f"{i}".encode(), "application/json")},
        ).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(upload, range(4))) == [201, 201, 201, 201]

    with db.connect() as conn:
        audits = conn.execute(
            text("SELECT action, project_id, metadata_json FROM audit_events WHERE action = 'artifact.download'")
        ).all()
    assert len(audits) == 2
    assert str(audits[0].project_id) == proj["id"]
    assert audits[0].metadata_json["byte_size"] == len(content)


@pytest.mark.integration
def test_artifact_upload_rejects_oversized_unauth_bad_media_type_and_rollback_cleanup(
    owner: TestClient, make_app, new_client, db: Engine
) -> None:
    app = make_app(OPENTRACE_MAX_UPLOAD_BYTES=10)
    with TestClient(app) as client:
        # Unauthenticated oversized upload returns 401 before body limits or disk writes.
        unauth = client.post(
            "/api/v1/artifacts",
            data={"kind": "dataset_upload"},
            files={"file": ("big.bin", b"0123456789" * 10_000, "application/octet-stream")},
        )
        assert unauth.status_code == 401

        client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "correct horse battery"})
        client.headers["X-CSRF-Token"] = client.cookies["ot_csrf"]
        too_big = client.post(
            "/api/v1/artifacts",
            data={"kind": "dataset_upload"},
            files={"file": ("data.bin", b"0123456789abcdef", "application/octet-stream")},
        )
        assert too_big.status_code == 413

        # Explicit media_type rejects parameters and CRLF header injection.
        for bad_mime in ("text/plain; charset=utf-8", "text/plain\r\nX-Inject: 1"):
            resp = client.post(
                "/api/v1/artifacts",
                data={"kind": "dataset_upload", "media_type": bad_mime},
                files={"file": ("ok.txt", b"hi")},
            )
            assert resp.status_code == 422

    # Post-flush DB rollback via service layer deletes the newly written file on disk.
    from opentrace_server.api.deps import Principal
    from opentrace_server.services import artifacts as art_svc

    ws_id = uuid.UUID(owner.get("/api/v1/auth/me").json()["workspace"]["id"])
    principal = Principal(user_id=None, workspace_id=ws_id, role="admin", scopes=frozenset({"read", "write", "admin"}))
    with owner.app.state.sessions() as session:
        art = art_svc.create_artifact(
            session,
            owner.app.state.storage,
            principal,
            project_id=None,
            kind="dataset_upload",
            media_type="text/plain",
            sensitive=False,
            chunks=[b"rolled back"],
            max_bytes=1024,
        )
        key = art.storage_key
        assert owner.app.state.storage.exists(key) is True
        session.rollback()
        assert owner.app.state.storage.exists(key) is False

    with db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM artifacts")).scalar_one() == 0


@pytest.mark.integration
def test_artifact_permissions_sensitive_gating_tenant_isolation_and_audit_safety(
    owner: TestClient, login_as, new_client, bearer, db: Engine
) -> None:
    p1 = owner.post("/api/v1/projects", json={"name": "P1"}).json()
    p2 = owner.post("/api/v1/projects", json={"name": "P2"}).json()
    add_member(owner, "member@example.com", "member")
    add_member(owner, "viewer@example.com", "viewer")
    member = login_as("member@example.com", PW)
    viewer = login_as("viewer@example.com", PW)

    regular = owner.post(
        "/api/v1/artifacts",
        data={"project_id": p1["id"], "kind": "run_export"},
        files={"file": ("out.json", b"{}", "application/json")},
    ).json()
    sensitive = owner.post(
        "/api/v1/artifacts",
        data={"project_id": p1["id"], "kind": "observation_content", "sensitive": "true"},
        files={"file": ("obs.json", b'{"secret":"prompt"}', "application/json")},
    ).json()
    ws_level = owner.post(
        "/api/v1/artifacts",
        data={"kind": "dataset_upload"},
        files={"file": ("ws.txt", b"ws", "text/plain")},
    ).json()

    admin_key = owner.post("/api/v1/api-keys", json={"name": "adm", "scopes": ["read", "admin"]}).json()["key"]

    # Viewer cannot upload; viewer/member can download non-sensitive, blocked from sensitive content.
    assert viewer.post("/api/v1/artifacts", files={"file": ("x.txt", b"x")}).status_code == 403
    assert viewer.get(regular["download_url"]).status_code == 200
    assert viewer.get(sensitive["download_url"]).status_code == 403
    assert member.get(sensitive["download_url"]).status_code == 403
    assert owner.get(sensitive["download_url"]).status_code == 200
    assert new_client().get(sensitive["download_url"], headers=bearer(admin_key)).status_code == 200

    # Cross-workspace gets 404.
    second_workspace(db)
    other = login_as("other@example.com", PW)
    assert other.get(f"/api/v1/artifacts/{regular['id']}").status_code == 404
    assert other.get(regular["download_url"]).status_code == 404

    # Project-scoped API key isolation returns consistent "artifact not found" 404.
    p2_key = owner.post(
        "/api/v1/api-keys", json={"name": "p2", "scopes": ["read", "write"], "project_id": p2["id"]}
    ).json()["key"]
    client = new_client()
    cross_meta = client.get(f"/api/v1/artifacts/{regular['id']}", headers=bearer(p2_key))
    assert cross_meta.status_code == 404
    assert cross_meta.json()["error"]["message"] == "artifact not found"
    assert client.get(regular["download_url"], headers=bearer(p2_key)).status_code == 404
    assert client.get(f"/api/v1/artifacts/{ws_level['id']}", headers=bearer(p2_key)).status_code == 404
    assert (
        client.post(
            "/api/v1/artifacts",
            headers=bearer(p2_key),
            data={"project_id": p1["id"]},
            files={"file": ("a.txt", b"a")},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/artifacts",
            headers=bearer(p2_key),
            files={"file": ("a.txt", b"a")},
        ).status_code
        == 403
    )

    def download_audit_count() -> int:
        with db.connect() as conn:
            return conn.execute(
                text("SELECT count(*) FROM audit_events WHERE action = 'artifact.download'")
            ).scalar_one()

    before_failures = download_audit_count()
    assert before_failures == 3

    # Expired artifact returns 404 without recording audit.
    with db.begin() as conn:
        conn.execute(
            text("UPDATE artifacts SET expires_at = :exp WHERE id = :i"),
            {"exp": datetime.now(UTC) - timedelta(seconds=1), "i": uuid.UUID(regular["id"])},
        )
    assert owner.get(f"/api/v1/artifacts/{regular['id']}").status_code == 404
    assert owner.get(regular["download_url"]).status_code == 404

    # Missing file on disk returns 404 without recording audit.
    with db.connect() as conn:
        ws_key = conn.execute(
            text("SELECT storage_key FROM artifacts WHERE id = :i"), {"i": uuid.UUID(ws_level["id"])}
        ).scalar_one()
    owner.app.state.storage.delete(ws_key)
    assert owner.get(ws_level["download_url"]).status_code == 404

    # Soft-deleted project hides its artifacts on upload, metadata, and download without recording audit.
    with db.begin() as conn:
        conn.execute(text("UPDATE projects SET deleted_at = now() WHERE id = :i"), {"i": uuid.UUID(p1["id"])})
    assert owner.get(f"/api/v1/artifacts/{sensitive['id']}").status_code == 404
    assert owner.get(sensitive["download_url"]).status_code == 404
    assert (
        owner.post(
            "/api/v1/artifacts",
            data={"project_id": p1["id"]},
            files={"file": ("late.txt", b"late")},
        ).status_code
        == 404
    )
    assert download_audit_count() == before_failures


@pytest.mark.integration
def test_download_audit_persists_even_when_stream_aborts_and_fd_closes(
    owner: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = owner.post("/api/v1/projects", json={"name": "StreamAbort"}).json()
    art = owner.post(
        "/api/v1/artifacts",
        data={"project_id": proj["id"], "kind": "judge_evidence", "sensitive": "true"},
        files={"file": ("ev.txt", b"sensitive payload", "text/plain")},
    ).json()

    closed = False
    orig_open = owner.app.state.storage.open

    class FailingStream:
        def __init__(self, inner):
            self._inner = inner

        def read(self, size: int = -1) -> bytes:
            raise OSError("simulated disconnect during stream")

        def close(self) -> None:
            nonlocal closed
            closed = True
            self._inner.close()

    monkeypatch.setattr(owner.app.state.storage, "open", lambda key: FailingStream(orig_open(key)))
    with (
        TestClient(owner.app, raise_server_exceptions=True, cookies=owner.cookies) as strict,
        pytest.raises(OSError, match="simulated disconnect"),
    ):
        strict.get(art["download_url"])
    assert closed is True
    with db.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM audit_events WHERE action = 'artifact.download'")).scalar_one()
    assert count == 1
