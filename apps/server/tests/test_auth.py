import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration
CREDS = {"email": "owner@example.com", "password": "correct horse battery"}


def fresh_client(owner: TestClient) -> TestClient:
    """A second browser against the same application."""
    return TestClient(owner.app, raise_server_exceptions=False)


def set_cookie_headers(resp) -> dict[str, str]:
    return {h.split("=", 1)[0]: h for h in resp.headers.get_list("set-cookie")}


def test_login_sets_httponly_lax_cookies_and_me_works(owner: TestClient) -> None:
    client = fresh_client(owner)
    resp = client.post("/api/v1/auth/login", json={**CREDS, "email": "OWNER@example.com"})  # case-insensitive
    assert resp.status_code == 200
    cookies = set_cookie_headers(resp)
    assert "HttpOnly" in cookies["ot_session"]
    assert "SameSite=lax" in cookies["ot_session"]
    assert "HttpOnly" not in cookies["ot_csrf"]  # the dashboard must read it
    assert "Secure" not in cookies["ot_session"]  # plain-http localhost base URL
    assert client.get("/api/v1/auth/me").json()["role"] == "owner"


def test_cookies_are_secure_for_non_localhost_base_urls(owner: TestClient, make_app) -> None:
    app = make_app(OPENTRACE_BASE_URL="https://opentrace.example.com")
    with TestClient(app, base_url="https://opentrace.example.com") as client:
        cookies = set_cookie_headers(client.post("/api/v1/auth/login", json=CREDS))
    assert "Secure" in cookies["ot_session"]
    assert "Secure" in cookies["ot_csrf"]


def test_wrong_password_and_unknown_user_look_the_same(owner: TestClient, db: Engine) -> None:
    client = fresh_client(owner)
    wrong = client.post("/api/v1/auth/login", json={**CREDS, "password": "wrong password!!"})
    unknown = client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong password!!"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert "ot_session" not in client.cookies
    with db.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT action, metadata_json FROM audit_events WHERE action = 'auth.login_failed' ORDER BY created_at"
            )
        ).all()
    assert [r.metadata_json["known_account"] for r in rows] == [True, False]
    assert "wrong password" not in str(rows)


def test_unauthenticated_requests_get_401(api: TestClient) -> None:
    assert api.get("/api/v1/auth/me").status_code == 401
    api.cookies.set("ot_session", "forged-token")
    assert api.get("/api/v1/auth/me").json()["error"]["code"] == "unauthenticated"


def test_unsafe_cookie_requests_need_a_matching_csrf_header(owner: TestClient) -> None:
    del owner.headers["X-CSRF-Token"]
    assert owner.post("/api/v1/auth/logout").json()["error"]["code"] == "csrf_failed"
    assert owner.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert owner.get("/api/v1/auth/me").status_code == 200  # still logged in
    assert owner.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner.cookies["ot_csrf"]}).status_code == 204


def test_logout_revokes_the_session_server_side(owner: TestClient, db: Engine) -> None:
    stolen = owner.cookies["ot_session"]
    assert owner.post("/api/v1/auth/logout").status_code == 204
    assert "ot_session" not in owner.cookies
    replay = fresh_client(owner)
    replay.cookies.set("ot_session", stolen)
    assert replay.get("/api/v1/auth/me").status_code == 401
    with db.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_events ORDER BY created_at")).scalars().all()
    assert actions == ["auth.setup", "auth.logout"]


def test_repeated_failed_logins_are_throttled_then_reset_on_success(owner: TestClient) -> None:
    client = fresh_client(owner)
    bad = {**CREDS, "password": "wrong password!!"}
    codes = [client.post("/api/v1/auth/login", json=bad).status_code for _ in range(7)]
    assert codes == [401] * 5 + [429] * 2
    assert client.post("/api/v1/auth/login", json=CREDS).status_code == 429  # even the right password waits


def test_successful_login_resets_the_counter(owner: TestClient) -> None:
    client = fresh_client(owner)
    bad = {**CREDS, "password": "wrong password!!"}
    for _ in range(3):
        client.post("/api/v1/auth/login", json=bad)
    assert client.post("/api/v1/auth/login", json=CREDS).status_code == 200
    assert [client.post("/api/v1/auth/login", json=bad).status_code for _ in range(5)] == [401] * 5


def test_deactivated_users_and_expired_sessions_are_rejected(owner: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(text("UPDATE sessions SET last_seen_at = now() - interval '13 hours'"))
    assert owner.get("/api/v1/auth/me").status_code == 401  # idle timeout
    with db.begin() as conn:
        conn.execute(text("UPDATE sessions SET last_seen_at = now(), expires_at = now() - interval '1 second'"))
    assert owner.get("/api/v1/auth/me").status_code == 401  # absolute timeout
    with db.begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = now() + interval '1 day'"))
        conn.execute(text("UPDATE users SET is_active = false"))
    assert owner.get("/api/v1/auth/me").status_code == 401
    assert fresh_client(owner).post("/api/v1/auth/login", json=CREDS).status_code == 401


def test_logout_revokes_cookie_session_even_with_bearer_and_rejects_missing_cookie(
    owner: TestClient, new_client, bearer
) -> None:
    raw = owner.post("/api/v1/api-keys", json={"name": "k", "scopes": ["read"]}).json()["key"]
    assert new_client().post("/api/v1/auth/logout", headers=bearer(raw)).status_code == 401
    stolen = owner.cookies["ot_session"]
    resp = owner.post("/api/v1/auth/logout", headers=bearer(raw))
    assert resp.status_code == 204
    assert "ot_session" not in owner.cookies
    replay = fresh_client(owner)
    replay.cookies.set("ot_session", stolen)
    assert replay.get("/api/v1/auth/me").status_code == 401


def test_logout_sets_secure_flag_on_https(owner: TestClient, make_app) -> None:
    app = make_app(OPENTRACE_BASE_URL="https://opentrace.example.com")
    with TestClient(app, base_url="https://opentrace.example.com") as client:
        client.post("/api/v1/auth/login", json=CREDS)
        resp = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": client.cookies["ot_csrf"]})
    assert resp.status_code == 204
    cookies = set_cookie_headers(resp)
    assert "Secure" in cookies["ot_session"]
    assert "Secure" in cookies["ot_csrf"]


def test_login_audit_and_multi_workspace_unknown_email_isolation(owner: TestClient, db: Engine) -> None:
    import uuid

    assert fresh_client(owner).post("/api/v1/auth/login", json=CREDS).status_code == 200
    with db.begin() as conn:
        conn.execute(text("INSERT INTO workspaces (id, name, slug) VALUES (:i, 'Other', 'other')"), {"i": uuid.uuid4()})
    assert (
        fresh_client(owner)
        .post("/api/v1/auth/login", json={"email": "ghost@example.com", "password": "wrong password!!"})
        .status_code
        == 401
    )
    with db.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_events ORDER BY created_at")).scalars().all()
    assert actions == ["auth.setup", "auth.login"]


def test_nul_byte_in_login_email_returns_422(owner: TestClient) -> None:
    resp = fresh_client(owner).post("/api/v1/auth/login", json={"email": "a\x00@b.com", "password": "wrong password!!"})
    assert resp.status_code == 422
