"""First-run setup, login, logout and the current principal (D-015)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from opentrace_server.api.deps import (
    CSRF_COOKIE,
    ROLE_SCOPES,
    SESSION_ABSOLUTE,
    SESSION_COOKIE,
    Principal,
    client_ip,
    get_db,
    require_principal,
    session_principal,
)
from opentrace_server.db.models import User, Workspace, WorkspaceMember
from opentrace_server.errors import ApiError
from opentrace_server.security import passwords, tokens
from opentrace_server.services import audit, auth

router = APIRouter(tags=["auth"])
Db = Annotated[Session, Depends(get_db)]

EMAIL = Field(min_length=3, max_length=254, pattern=r"^[^\x00@\s]+@[^\x00@\s]+\.[^\x00@\s]+$")
NO_NUL = r"^[^\x00]*$"
LOGIN_WINDOW = 15 * 60
LOGIN_LIMIT_PER_EMAIL = 5
LOGIN_LIMIT_PER_IP = 30
SETUP_LIMIT_PER_IP = 10


class SetupStatus(BaseModel):
    setup_required: bool
    setup_enabled: bool = Field(description="false until OPENTRACE_BOOTSTRAP_TOKEN is configured")


class SetupRequest(BaseModel):
    bootstrap_token: str = Field(min_length=1, max_length=512, pattern=NO_NUL)
    email: str = EMAIL
    password: str = Field(min_length=1, max_length=passwords.MAX_LENGTH)
    display_name: str | None = Field(default=None, max_length=120, pattern=NO_NUL)
    workspace_name: str = Field(default="Default workspace", min_length=1, max_length=120, pattern=NO_NUL)


class LoginRequest(BaseModel):
    email: str = EMAIL
    password: str = Field(min_length=1, max_length=passwords.MAX_LENGTH)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class SessionOut(BaseModel):
    user: UserOut | None = Field(description="null when authenticated with an API key")
    workspace: WorkspaceOut
    role: str
    scopes: list[str]
    api_key_id: uuid.UUID | None = None


def _session_out(
    user: User | None, workspace: Workspace, role: str, scopes: frozenset[str], api_key_id: uuid.UUID | None = None
) -> SessionOut:
    return SessionOut(
        user=UserOut(id=user.id, email=user.email, display_name=user.display_name) if user else None,
        workspace=WorkspaceOut(id=workspace.id, name=workspace.name, slug=workspace.slug),
        role=role,
        scopes=sorted(scopes),
        api_key_id=api_key_id,
    )


def _set_cookies(request: Request, response: Response, login: auth.Login) -> None:
    secure = request.app.state.settings.secure_cookies
    max_age = int(SESSION_ABSOLUTE.total_seconds())
    response.set_cookie(
        SESSION_COOKIE, login.session_token, max_age=max_age, httponly=True, secure=secure, samesite="lax", path="/"
    )
    # Readable by the dashboard so it can echo it in X-CSRF-Token (double submit).
    response.set_cookie(
        CSRF_COOKIE, login.csrf_token, max_age=max_age, httponly=False, secure=secure, samesite="lax", path="/"
    )


def _throttle(request: Request, key: str, limit: int, window: int = LOGIN_WINDOW) -> None:
    if not request.app.state.limiter.hit(key, limit, window):
        raise ApiError(429, "too_many_attempts", "Too many attempts. Try again later.")


@router.get("/setup/status")
def setup_status(request: Request, db: Db) -> SetupStatus:
    return SetupStatus(
        setup_required=auth.user_count(db) == 0, setup_enabled=bool(request.app.state.settings.bootstrap_token)
    )


@router.post("/setup", status_code=201)
def setup(body: SetupRequest, request: Request, response: Response, db: Db) -> SessionOut:
    ip = client_ip(request)
    _throttle(request, f"setup:{ip}", SETUP_LIMIT_PER_IP)
    configured = request.app.state.settings.bootstrap_token
    if not configured:
        raise ApiError(403, "setup_disabled", "Set OPENTRACE_BOOTSTRAP_TOKEN (run `opentrace init`) to enable setup.")
    if not tokens.same(body.bootstrap_token, configured.get_secret_value()):
        raise ApiError(403, "invalid_bootstrap_token", "The bootstrap token is not valid.")
    problem = passwords.validate_new_password(body.password)
    if problem:
        raise ApiError(422, "weak_password", problem)
    user = auth.create_owner(
        db, email=body.email, password=body.password, display_name=body.display_name, workspace_name=body.workspace_name
    )
    if user is None:
        raise ApiError(409, "setup_already_completed", "Setup has already been completed.")
    login = auth.open_session(db, user, client_ip=ip, user_agent=request.headers.get("user-agent"))
    if login is None:  # cannot happen: the owner membership was just created
        raise ApiError(500, "internal_error", "An unexpected error occurred.")
    audit.record(
        db,
        workspace_id=login.workspace.id,
        action="auth.setup",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        client_ip=ip,
    )
    _set_cookies(request, response, login)
    return _session_out(user, login.workspace, login.role, ROLE_SCOPES[login.role])


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, response: Response, db: Db) -> SessionOut:
    ip = client_ip(request)
    email_key = f"login:email:{tokens.token_hash(body.email.lower())[:32]}"
    _throttle(request, f"login:ip:{ip}", LOGIN_LIMIT_PER_IP)
    _throttle(request, email_key, LOGIN_LIMIT_PER_EMAIL)
    user = auth.check_credentials(db, body.email, body.password)
    result = auth.open_session(db, user, client_ip=ip, user_agent=request.headers.get("user-agent")) if user else None
    if user is None or result is None:
        known = auth.find_user(db, body.email)
        if known is not None:
            workspace_id = db.scalar(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == known.id))
        else:
            ws_ids = list(db.scalars(select(Workspace.id).limit(2)))
            workspace_id = ws_ids[0] if len(ws_ids) == 1 else None
        if workspace_id is not None:
            audit.record(
                db,
                workspace_id=workspace_id,
                action="auth.login_failed",
                actor_user_id=known.id if known else None,
                metadata={"known_account": known is not None},
                client_ip=ip,
            )
            db.commit()  # keep the audit event even though the request fails
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
    request.app.state.limiter.reset(email_key)
    audit.record(db, workspace_id=result.workspace.id, action="auth.login", actor_user_id=user.id, client_ip=ip)
    _set_cookies(request, response, result)
    return _session_out(user, result.workspace, result.role, ROLE_SCOPES[result.role])


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Db) -> None:
    principal = session_principal(request, db)
    if principal is None or principal.session_id is None:
        raise ApiError(401, "unauthenticated", "Authentication required.")
    auth.revoke_session(db, principal.session_id)
    audit.record(
        db,
        workspace_id=principal.workspace_id,
        action="auth.logout",
        actor_user_id=principal.user_id,
        client_ip=client_ip(request),
    )
    secure = request.app.state.settings.secure_cookies
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=secure, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", httponly=False, secure=secure, samesite="lax")


@router.get("/auth/me")
def me(db: Db, principal: Annotated[Principal, Depends(require_principal)]) -> SessionOut:
    user = db.get(User, principal.user_id) if principal.user_id else None
    workspace = db.get(Workspace, principal.workspace_id)
    if workspace is None or (principal.user_id and user is None):
        raise ApiError(401, "unauthenticated", "Authentication required.")
    return _session_out(user, workspace, principal.role, principal.scopes, principal.api_key_id)
