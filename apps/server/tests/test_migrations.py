import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, create_engine, inspect, text

from opentrace_server.db import migrate

pytestmark = pytest.mark.integration

EXPECTED = {
    "workspaces",
    "users",
    "workspace_members",
    "sessions",
    "api_keys",
    "projects",
    "audit_events",
    "artifacts",
    "outbox_events",
    "project_deletions",
    "models",
    "model_versions",
    "datasets",
    "dataset_versions",
    "dataset_cases",
}


def tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def test_migrations_upgrade_downgrade_and_reupgrade(migrated: str) -> None:
    migrate.downgrade(migrated, "base")
    assert tables(migrated) == set()
    migrate.upgrade(migrated)
    assert tables(migrated) >= EXPECTED
    migrate.downgrade(migrated, "base")
    migrate.upgrade(migrated)
    assert tables(migrated) >= EXPECTED


def test_models_and_migrations_have_not_drifted(migrated: str) -> None:
    migrate.check(migrated)  # raises if autogenerate would emit any change


def insert_workspace(conn: sa.Connection, slug: str) -> uuid.UUID:
    wid = uuid.uuid4()
    conn.execute(text("INSERT INTO workspaces (id, name, slug) VALUES (:id, :slug, :slug)"), {"id": wid, "slug": slug})
    return wid


def insert_project(conn: sa.Connection, workspace_id: uuid.UUID, slug: str) -> uuid.UUID:
    pid = uuid.uuid4()
    conn.execute(
        text("INSERT INTO projects (id, workspace_id, name, slug) VALUES (:id, :w, :s, :s)"),
        {"id": pid, "w": workspace_id, "s": slug},
    )
    return pid


def test_database_rejects_cross_workspace_project_references(db: Engine) -> None:
    with db.begin() as conn:
        ws_a, ws_b = insert_workspace(conn, "a"), insert_workspace(conn, "b")
        project_a = insert_project(conn, ws_a, "pa")
    for table, columns, values in [
        (
            "artifacts",
            "id, workspace_id, project_id, kind, storage_key, media_type, byte_size, sha256",
            ":id, :w, :p, 'run_export', :key, 'application/json', 0, 'sha256:x'",
        ),
        (
            "api_keys",
            "id, workspace_id, project_id, name, key_prefix, key_hash, scopes",
            ":id, :w, :p, 'k', :key, 'h', ARRAY['read']",
        ),
    ]:
        with pytest.raises(sa.exc.IntegrityError, match="foreign key"), db.begin() as conn:
            conn.execute(
                text(f"INSERT INTO {table} ({columns}) VALUES ({values})"),  # noqa: S608 constants only
                {"id": uuid.uuid4(), "w": ws_b, "p": project_a, "key": str(uuid.uuid4())},
            )


def test_check_constraints_reject_bad_values(db: Engine) -> None:
    with db.begin() as conn:
        ws = insert_workspace(conn, "c")
    with pytest.raises(sa.exc.IntegrityError, match="ck_projects_content_capture_violation"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id, workspace_id, name, slug, content_capture_violation) "
                "VALUES (:id, :w, 'p', 'p', 'keep')"
            ),
            {"id": uuid.uuid4(), "w": ws},
        )
    with pytest.raises(sa.exc.IntegrityError, match="ck_api_keys_scopes"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO api_keys (id, workspace_id, name, key_prefix, key_hash, scopes) "
                "VALUES (:id, :w, 'k', 'pfx', 'h', ARRAY['root'])"
            ),
            {"id": uuid.uuid4(), "w": ws},
        )


def test_emails_are_unique_case_insensitively(db: Engine) -> None:
    insert = text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, 'x')")
    with db.begin() as conn:
        conn.execute(insert, {"id": uuid.uuid4(), "e": "Owner@Example.com"})
    with pytest.raises(sa.exc.IntegrityError, match="uq_users_lower_email"), db.begin() as conn:
        conn.execute(insert, {"id": uuid.uuid4(), "e": "owner@example.COM"})


def test_every_model_enum_value_is_allowed_by_the_migrated_checks(db: Engine) -> None:
    """Autogenerate cannot see CHECK constraints, so a tuple edited without a migration fails here."""
    from opentrace_server.db.models.identity import ROLES
    from opentrace_server.db.models.projects import ARTIFACT_KINDS, ASYNC_STATUSES, OUTBOX_KINDS

    with db.begin() as conn:
        ws = insert_workspace(conn, "enums")
        project = insert_project(conn, ws, "p")
        for role in ROLES:
            user = uuid.uuid4()
            conn.execute(
                text("INSERT INTO users (id, email, password_hash) VALUES (:i, :e, 'x')"),
                {"i": user, "e": f"{role}@example.com"},
            )
            conn.execute(
                text("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (:w, :u, :r)"),
                {"w": ws, "u": user, "r": role},
            )
        for kind in ARTIFACT_KINDS:
            conn.execute(
                text(
                    "INSERT INTO artifacts (id, workspace_id, kind, storage_key, media_type, byte_size, sha256) "
                    "VALUES (:i, :w, :k, :key, 'text/plain', 0, 'sha256:x')"
                ),
                {"i": uuid.uuid4(), "w": ws, "k": kind, "key": kind},
            )
        for status in ASYNC_STATUSES:
            conn.execute(
                text("INSERT INTO project_deletions (id, workspace_id, project_id, status) VALUES (:i, :w, :p, :s)"),
                {"i": uuid.uuid4(), "w": ws, "p": project, "s": status},
            )
        for kind in OUTBOX_KINDS:
            conn.execute(
                text("INSERT INTO outbox_events (workspace_id, kind, resource_id) VALUES (:w, :k, :r)"),
                {"w": ws, "k": kind, "r": uuid.uuid4()},
            )

        from opentrace_server.db.models.datasets import DATASET_SOURCE_FORMATS

        ds_id = uuid.uuid4()
        conn.execute(
            text("INSERT INTO datasets (id, workspace_id, project_id, name, slug) VALUES (:i, :w, :p, 'ds', 'ds')"),
            {"i": ds_id, "w": ws, "p": project},
        )
        for v_idx, fmt in enumerate(DATASET_SOURCE_FORMATS, start=1):
            ver_id = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO dataset_versions "
                    "(id, workspace_id, project_id, dataset_id, version_number, case_count, "
                    "content_hash, source_format) "
                    "VALUES (:i, :w, :p, :d, :vn, 1, 'sha256:0', :sf)"
                ),
                {"i": ver_id, "w": ws, "p": project, "d": ds_id, "vn": v_idx, "sf": fmt},
            )
            conn.execute(
                text(
                    "INSERT INTO dataset_cases "
                    "(id, workspace_id, project_id, dataset_version_id, position, case_key, case_hash, case_json) "
                    "VALUES (:i, :w, :p, :v, 0, 'c1', 'sha256:1', '{}'::jsonb)"
                ),
                {"i": uuid.uuid4(), "w": ws, "p": project, "v": ver_id},
            )

        from opentrace_server.db.models.registry import ENDPOINT_SCOPES, MODEL_PROVIDER_TYPES

        for idx, provider in enumerate(MODEL_PROVIDER_TYPES):
            for scope in ENDPOINT_SCOPES:
                model_id = uuid.uuid4()
                conn.execute(
                    text(
                        "INSERT INTO models "
                        "(id, workspace_id, project_id, name, provider_type, model_identifier, "
                        "endpoint_scope, secret_ref) "
                        "VALUES (:i, :w, :p, :n, :pt, 'id', :es, :sr)"
                    ),
                    {
                        "i": model_id,
                        "w": ws,
                        "p": project,
                        "n": f"{provider}-{scope}-{idx}",
                        "pt": provider,
                        "es": scope,
                        "sr": "env:API_KEY" if scope == "remote" else None,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO model_versions "
                        "(id, workspace_id, project_id, model_id, version_number, "
                        "provider_type, model_identifier, endpoint_scope, config_hash) "
                        "VALUES (:i, :w, :p, :m, 1, :pt, 'id', :es, 'sha256:0')"
                    ),
                    {"i": uuid.uuid4(), "w": ws, "p": project, "m": model_id, "pt": provider, "es": scope},
                )


def test_unknown_outbox_kind_is_rejected(db: Engine) -> None:
    with db.begin() as conn:
        ws = insert_workspace(conn, "outbox")
    with pytest.raises(sa.exc.IntegrityError, match="ck_outbox_events_kind"), db.begin() as conn:
        conn.execute(
            text("INSERT INTO outbox_events (workspace_id, kind, resource_id) VALUES (:w, 'run.exec', :r)"),
            {"w": ws, "r": uuid.uuid4()},
        )


def test_sessions_require_membership_and_end_with_it(db: Engine) -> None:
    session = text(
        "INSERT INTO sessions (id, workspace_id, user_id, token_hash, expires_at) "
        "VALUES (:i, :w, :u, :t, now() + interval '1 day')"
    )
    with db.begin() as conn:
        ws_a, ws_b = insert_workspace(conn, "sa"), insert_workspace(conn, "sb")
        user = uuid.uuid4()
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:i, 'm@example.com', 'x')"), {"i": user}
        )
        conn.execute(
            text("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (:w, :u, 'member')"),
            {"w": ws_a, "u": user},
        )
        conn.execute(session, {"i": uuid.uuid4(), "w": ws_a, "u": user, "t": "t1"})
    with pytest.raises(sa.exc.IntegrityError, match="fk_sessions_membership"), db.begin() as conn:
        conn.execute(session, {"i": uuid.uuid4(), "w": ws_b, "u": user, "t": "t2"})  # not a member of B
    with db.begin() as conn:
        conn.execute(text("DELETE FROM workspace_members WHERE user_id = :u"), {"u": user})
        assert conn.execute(text("SELECT count(*) FROM sessions")).scalar_one() == 0


def test_model_versions_reject_cross_project_models_and_bad_secret_ref(db: Engine) -> None:
    with db.begin() as conn:
        ws = insert_workspace(conn, "models-tenant")
        p_a = insert_project(conn, ws, "pa")
        p_b = insert_project(conn, ws, "pb")
        m_a = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO models (id, workspace_id, project_id, name, provider_type, model_identifier) "
                "VALUES (:i, :w, :p, 'm', 'fake', 'fake-id')"
            ),
            {"i": m_a, "w": ws, "p": p_a},
        )
    with pytest.raises(sa.exc.IntegrityError, match="fk_model_versions_project_model"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO model_versions "
                "(id, workspace_id, project_id, model_id, version_number, "
                "provider_type, model_identifier, config_hash) "
                "VALUES (:i, :w, :p, :m, 1, 'fake', 'fake-id', 'sha256:0')"
            ),
            {"i": uuid.uuid4(), "w": ws, "p": p_b, "m": m_a},
        )
    with pytest.raises(sa.exc.IntegrityError, match="ck_models_secret_ref"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO models (id, workspace_id, project_id, name, provider_type, model_identifier, secret_ref) "
                "VALUES (:i, :w, :p, 'bad', 'openai_compatible', 'm', 'plaintext-literal')"
            ),
            {"i": uuid.uuid4(), "w": ws, "p": p_a},
        )


def test_dataset_versions_and_cases_reject_cross_project_refs(db: Engine) -> None:
    with db.begin() as conn:
        ws = insert_workspace(conn, "ds-tenant")
        p_a = insert_project(conn, ws, "pa")
        p_b = insert_project(conn, ws, "pb")
        ds_a = uuid.uuid4()
        ver_a = uuid.uuid4()
        conn.execute(
            text("INSERT INTO datasets (id, workspace_id, project_id, name, slug) VALUES (:i, :w, :p, 'd', 'd')"),
            {"i": ds_a, "w": ws, "p": p_a},
        )
        conn.execute(
            text(
                "INSERT INTO dataset_versions "
                "(id, workspace_id, project_id, dataset_id, version_number, case_count, content_hash, source_format) "
                "VALUES (:i, :w, :p, :d, 1, 1, 'sha256:0', 'jsonl')"
            ),
            {"i": ver_a, "w": ws, "p": p_a, "d": ds_a},
        )
    with pytest.raises(sa.exc.IntegrityError, match="fk_dataset_versions_project_dataset"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO dataset_versions "
                "(id, workspace_id, project_id, dataset_id, version_number, case_count, content_hash, source_format) "
                "VALUES (:i, :w, :p, :d, 2, 1, 'sha256:0', 'jsonl')"
            ),
            {"i": uuid.uuid4(), "w": ws, "p": p_b, "d": ds_a},
        )
    with pytest.raises(sa.exc.IntegrityError, match="fk_dataset_cases_project_version"), db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO dataset_cases "
                "(id, workspace_id, project_id, dataset_version_id, position, case_key, case_hash, case_json) "
                "VALUES (:i, :w, :p, :v, 0, 'c1', 'sha256:1', '{}'::jsonb)"
            ),
            {"i": uuid.uuid4(), "w": ws, "p": p_b, "v": ver_a},
        )
