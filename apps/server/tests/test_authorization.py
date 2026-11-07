import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from opentrace_server.security import passwords

pytestmark = pytest.mark.integration
PW = "another long password"


def add_member(owner: TestClient, email: str, role: str) -> dict:
    resp = owner.post("/api/v1/members", json={"email": email, "password": PW, "role": role})
    assert resp.status_code == 201, resp.text
    return resp.json()


def second_workspace(db: Engine, email: str = "other@example.com") -> None:
    """A separate tenant with its own owner, created directly in the database."""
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


def test_members_are_created_by_admins_only(owner: TestClient, login_as) -> None:
    add_member(owner, "member@example.com", "member")
    add_member(owner, "viewer@example.com", "viewer")
    for email in ("member@example.com", "viewer@example.com"):
        client = login_as(email, PW)
        assert client.get("/api/v1/members").status_code == 403
        assert client.post("/api/v1/members", json={"email": "x@example.com", "password": PW}).status_code == 403
        assert client.post("/api/v1/api-keys", json={"name": "k", "scopes": ["read"]}).status_code == 403
    assert login_as("viewer@example.com", PW).get("/api/v1/auth/me").json()["scopes"] == ["read"]
    assert len(owner.get("/api/v1/members").json()) == 3


def test_duplicate_email_and_weak_password_are_rejected(owner: TestClient) -> None:
    add_member(owner, "member@example.com", "member")
    dup = owner.post("/api/v1/members", json={"email": "MEMBER@example.com", "password": PW})
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "email_taken"
    assert owner.post("/api/v1/members", json={"email": "w@example.com", "password": "short"}).status_code == 422
    assert owner.get("/api/v1/auth/me").status_code == 200  # the failed insert did not break the session


def test_cross_workspace_resources_look_missing(owner: TestClient, db: Engine, login_as) -> None:
    key = owner.post("/api/v1/api-keys", json={"name": "a", "scopes": ["read"]}).json()
    member = add_member(owner, "member@example.com", "member")
    second_workspace(db)
    other = login_as("other@example.com", PW)
    assert other.get("/api/v1/api-keys").json() == []
    assert [m["email"] for m in other.get("/api/v1/members").json()] == ["other@example.com"]
    assert other.post(f"/api/v1/api-keys/{key['id']}:revoke").status_code == 404
    assert other.post(f"/api/v1/api-keys/{key['id']}:rotate").status_code == 404
    assert other.patch(f"/api/v1/members/{member['user_id']}", json={"role": "admin"}).status_code == 404
    assert owner.get("/api/v1/api-keys").json()[0]["revoked_at"] is None


def test_deactivation_revokes_sessions_and_keys(owner: TestClient, login_as, new_client, bearer, db: Engine) -> None:
    admin = add_member(owner, "admin@example.com", "admin")
    admin_client = login_as("admin@example.com", PW)
    raw = admin_client.post("/api/v1/api-keys", json={"name": "mine", "scopes": ["admin"]}).json()["key"]
    resp = owner.patch(f"/api/v1/members/{admin['user_id']}", json={"is_active": False})
    assert resp.json()["is_active"] is False
    assert admin_client.get("/api/v1/auth/me").status_code == 401
    assert new_client().get("/api/v1/auth/me", headers=bearer(raw)).status_code == 401
    assert (
        new_client().post("/api/v1/auth/login", json={"email": "admin@example.com", "password": PW}).status_code == 401
    )
    with db.connect() as conn:
        actions = (
            conn.execute(text("SELECT action FROM audit_events WHERE action LIKE 'member.%' ORDER BY created_at"))
            .scalars()
            .all()
        )
    assert actions == ["member.create", "member.deactivate"]


def test_demotion_revokes_keys_beyond_the_new_role(owner: TestClient, login_as, new_client, bearer) -> None:
    admin = add_member(owner, "admin@example.com", "admin")
    admin_client = login_as("admin@example.com", PW)
    keys = {
        scope: admin_client.post("/api/v1/api-keys", json={"name": scope, "scopes": [scope]}).json()["key"]
        for scope in ("read", "write", "admin")
    }
    assert owner.patch(f"/api/v1/members/{admin['user_id']}", json={"role": "viewer"}).json()["role"] == "viewer"
    status = {
        scope: new_client().get("/api/v1/auth/me", headers=bearer(raw)).status_code for scope, raw in keys.items()
    }
    assert status == {"read": 200, "write": 401, "admin": 401}
    assert admin_client.get("/api/v1/api-keys").status_code == 403  # the session lost admin too


def test_only_owners_change_owners(owner: TestClient, login_as) -> None:
    admin = add_member(owner, "admin@example.com", "admin")
    me = owner.get("/api/v1/auth/me").json()["user"]["id"]
    admin_client = login_as("admin@example.com", PW)
    assert admin_client.patch(f"/api/v1/members/{me}", json={"role": "viewer"}).status_code == 403
    assert admin_client.patch(f"/api/v1/members/{me}", json={"is_active": False}).status_code == 403
    assert admin_client.patch(f"/api/v1/members/{admin['user_id']}", json={"role": "owner"}).status_code == 403
    assert (
        admin_client.post(
            "/api/v1/members", json={"email": "o2@example.com", "password": PW, "role": "owner"}
        ).status_code
        == 403
    )
    assert owner.get("/api/v1/auth/me").json()["role"] == "owner"


def test_last_owner_cannot_be_demoted_or_deactivated(owner: TestClient) -> None:
    me = owner.get("/api/v1/auth/me").json()["user"]["id"]
    for change in ({"role": "admin"}, {"is_active": False}):
        resp = owner.patch(f"/api/v1/members/{me}", json=change)
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "last_owner"


def test_two_owners_demoting_each_other_leave_one_owner(owner: TestClient, login_as, db: Engine) -> None:
    second = add_member(owner, "owner2@example.com", "owner")
    first_id = owner.get("/api/v1/auth/me").json()["user"]["id"]
    other = login_as("owner2@example.com", PW)

    def demote(args: tuple[TestClient, str]) -> int:
        client, target = args
        return client.patch(f"/api/v1/members/{target}", json={"role": "admin"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(demote, [(owner, second["user_id"]), (other, first_id)]))
    with db.connect() as conn:
        owners = conn.execute(text("SELECT count(*) FROM workspace_members WHERE role = 'owner'")).scalar_one()
    assert owners == 1
    assert codes in ([200, 403], [200, 409])  # the loser is no longer an owner, or would remove the last one
