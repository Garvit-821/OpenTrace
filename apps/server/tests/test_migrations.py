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
