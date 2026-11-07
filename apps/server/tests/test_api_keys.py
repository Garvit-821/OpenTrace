from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration
ME = "/api/v1/auth/me"


def create_key(owner: TestClient, **body) -> dict:
    resp = owner.post("/api/v1/api-keys", json={"name": "ci", "scopes": ["read"], **body})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_key_is_returned_once_and_only_its_hash_is_stored(owner: TestClient, db: Engine) -> None:
    created = create_key(owner, scopes=["read", "write"])
    raw = created["key"]
    assert raw.startswith(f"otk_{created['key_prefix']}_")
    listed = owner.get("/api/v1/api-keys")
    assert raw not in listed.text
    assert "key_hash" not in listed.text
    with db.connect() as conn:
        row = conn.execute(text("SELECT key_prefix, key_hash FROM api_keys")).one()
        audit = conn.execute(
            text("SELECT metadata_json FROM audit_events WHERE action = 'api_key.create'")
        ).scalar_one()
    assert row.key_hash != raw
    assert raw.split("_", 2)[2] not in row.key_hash
    assert raw not in str(audit)


def test_key_authenticates_without_cookies_or_csrf(owner: TestClient, new_client, bearer) -> None:
    raw = create_key(owner, scopes=["read", "ingest"])["key"]
    resp = new_client().get(ME, headers=bearer(raw))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"] is None
    assert body["scopes"] == ["ingest", "read"]
    assert body["role"] == "member"


@pytest.mark.parametrize("bad", ["", "otk_short", "otk_abcdefgh_" + "x" * 43, "Basic abc", "otk_ABCD!@#$_" + "y" * 43])
def test_malformed_or_unknown_keys_get_401(api: TestClient, bad: str) -> None:
    resp = api.get(ME, headers={"Authorization": f"Bearer {bad}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_api_key"
    assert bad not in resp.text or bad == ""


def test_revoked_key_stops_working_on_the_next_request(owner: TestClient, new_client, bearer, db: Engine) -> None:
    created = create_key(owner)
    client = new_client()
    assert client.get(ME, headers=bearer(created["key"])).status_code == 200
    revoked = owner.post(f"/api/v1/api-keys/{created['id']}:revoke")
    assert revoked.status_code == 200
    assert revoked.json()["revoked_at"] is not None
    assert client.get(ME, headers=bearer(created["key"])).status_code == 401
    assert owner.post(f"/api/v1/api-keys/{created['id']}:revoke").status_code == 200  # idempotent
    with db.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM audit_events WHERE action = 'api_key.revoke'")).scalar_one()
    assert count == 1


def test_expired_key_is_rejected_and_past_expiry_refused(owner: TestClient, new_client, bearer, db: Engine) -> None:
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    assert owner.post("/api/v1/api-keys", json={"name": "x", "scopes": ["read"], "expires_at": past}).status_code == 422
    created = create_key(owner, expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat())
    with db.begin() as conn:
        conn.execute(text("UPDATE api_keys SET expires_at = now() - interval '1 second'"))
    assert new_client().get(ME, headers=bearer(created["key"])).status_code == 401


def test_rotation_issues_a_new_key_and_revokes_the_old(owner: TestClient, new_client, bearer) -> None:
    old = create_key(owner, scopes=["read", "write"])
    rotated = owner.post(f"/api/v1/api-keys/{old['id']}:rotate")
    assert rotated.status_code == 201
    new = rotated.json()
    assert new["rotated_from_id"] == old["id"]
    assert new["scopes"] == ["read", "write"]
    assert new["key"] != old["key"]
    client = new_client()
    assert client.get(ME, headers=bearer(old["key"])).status_code == 401
    assert client.get(ME, headers=bearer(new["key"])).status_code == 200
    assert owner.post(f"/api/v1/api-keys/{old['id']}:rotate").json()["error"]["code"] == "api_key_revoked"


def test_api_keys_cannot_manage_keys_even_with_admin_scope(owner: TestClient, new_client, bearer) -> None:
    raw = create_key(owner, scopes=["admin"])["key"]
    client = new_client()
    assert client.get("/api/v1/api-keys", headers=bearer(raw)).status_code == 403
    assert (
        client.post("/api/v1/api-keys", headers=bearer(raw), json={"name": "x", "scopes": ["read"]}).status_code == 403
    )


def test_bearer_key_wins_over_cookies_and_needs_no_csrf(owner: TestClient, bearer) -> None:
    raw = create_key(owner, scopes=["read"])["key"]
    del owner.headers["X-CSRF-Token"]
    resp = owner.post("/api/v1/api-keys", headers=bearer(raw), json={"name": "x", "scopes": ["read"]})
    assert resp.status_code == 403  # judged as the read-only key, not as the owner's cookie session
    assert resp.json()["error"]["code"] == "forbidden"


def test_custom_method_routes_do_not_shadow_each_other(owner: TestClient) -> None:
    created = create_key(owner)
    assert owner.post(f"/api/v1/api-keys/{created['id']}").status_code in (404, 405)
    assert owner.post(f"/api/v1/api-keys/{created['id']}:unknown").status_code in (404, 405)
    assert owner.post("/api/v1/api-keys/not-a-uuid:revoke").status_code == 422


def test_unknown_scope_or_project_is_rejected(owner: TestClient) -> None:
    assert owner.post("/api/v1/api-keys", json={"name": "x", "scopes": ["root"]}).status_code == 422
    assert owner.post("/api/v1/api-keys", json={"name": "x", "scopes": []}).status_code == 422
    missing = owner.post(
        "/api/v1/api-keys", json={"name": "x", "scopes": ["read"], "project_id": "019a0000-0000-7000-8000-000000000000"}
    )
    assert missing.status_code == 404
