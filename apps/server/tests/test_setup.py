from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from opentrace_server.app import create_app

pytestmark = pytest.mark.integration
TOKEN = "test-bootstrap-token"
BODY = {"bootstrap_token": TOKEN, "email": "owner@example.com", "password": "correct horse battery"}


def test_status_reports_setup_required_then_done(api: TestClient) -> None:
    assert api.get("/api/v1/setup/status").json() == {"setup_required": True, "setup_enabled": True}
    assert api.post("/api/v1/setup", json=BODY).status_code == 201
    assert api.get("/api/v1/setup/status").json()["setup_required"] is False


def test_setup_creates_owner_workspace_and_session(api: TestClient, db: Engine) -> None:
    resp = api.post("/api/v1/setup", json={**BODY, "workspace_name": "Qwen Lab", "display_name": "Owner"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["role"] == "owner"
    assert body["workspace"]["slug"] == "qwen-lab"
    assert "password" not in resp.text
    assert api.get("/api/v1/auth/me").json()["user"]["email"] == "owner@example.com"
    with db.connect() as conn:
        stored = conn.execute(text("SELECT password_hash FROM users")).scalar_one()
        actions = conn.execute(text("SELECT action FROM audit_events")).scalars().all()
        token_hash = conn.execute(text("SELECT token_hash FROM sessions")).scalar_one()
    assert stored.startswith("$argon2id$")
    assert actions == ["auth.setup"]
    assert token_hash != api.cookies["ot_session"]  # only the hash is stored


def test_wrong_or_missing_token_is_rejected(api: TestClient) -> None:
    wrong = api.post("/api/v1/setup", json={**BODY, "bootstrap_token": "nope"})
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "invalid_bootstrap_token"
    assert api.post("/api/v1/setup", json={k: v for k, v in BODY.items() if k != "bootstrap_token"}).status_code == 422
    assert api.get("/api/v1/setup/status").json()["setup_required"] is True


def test_setup_is_disabled_without_a_configured_token(db: Engine, make_settings) -> None:
    app = create_app(make_settings())
    with TestClient(app) as client:
        assert client.get("/api/v1/setup/status").json() == {"setup_required": True, "setup_enabled": False}
        resp = client.post("/api/v1/setup", json=BODY)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "setup_disabled"


def test_weak_password_is_rejected_without_echoing_it(api: TestClient) -> None:
    resp = api.post("/api/v1/setup", json={**BODY, "password": "short1"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "weak_password"
    assert "short1" not in resp.text


def test_setup_closes_after_first_owner(api: TestClient) -> None:
    assert api.post("/api/v1/setup", json=BODY).status_code == 201
    again = api.post("/api/v1/setup", json={**BODY, "email": "attacker@example.com"})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "setup_already_completed"


def test_exactly_one_concurrent_setup_wins(api: TestClient, db: Engine) -> None:
    def attempt(i: int) -> int:
        return api.post("/api/v1/setup", json={**BODY, "email": f"owner{i}@example.com"}).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = sorted(pool.map(attempt, range(6)))
    assert codes == [201, 409, 409, 409, 409, 409]
    with db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM workspaces")).scalar_one() == 1


def test_setup_attempts_are_throttled(api: TestClient) -> None:
    codes = [api.post("/api/v1/setup", json={**BODY, "bootstrap_token": "guess"}).status_code for _ in range(12)]
    assert codes[:10] == [403] * 10
    assert codes[10:] == [429, 429]
