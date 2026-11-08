"""Database errors must not carry bound values or driver messages into logs (D-011)."""

import logging
import sys

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from opentrace_server.db.session import make_engine
from opentrace_server.logs import RedactingFilter

pytestmark = pytest.mark.integration


def test_failed_query_logs_sqlstate_but_no_values(migrated: str) -> None:
    content = "-".join(["user", "prompt", "content"])
    engine = make_engine(migrated)
    try:
        with engine.connect() as conn, pytest.raises(DBAPIError) as caught:
            conn.execute(text("SELECT CAST(:v AS integer)"), {"v": content})
        assert content in str(caught.value.orig)  # PostgreSQL itself quotes the value...
        assert content not in str(caught.value).replace(str(caught.value.orig), "")  # ...SQLAlchemy adds none
        try:
            raise caught.value
        except DBAPIError:
            record = logging.LogRecord("t", logging.ERROR, __file__, 1, "query failed", None, sys.exc_info())
    finally:
        engine.dispose()
    RedactingFilter().filter(record)
    logged = logging.Formatter("%(message)s").format(record)
    assert content not in logged  # ...and the log keeps neither
    assert "sqlstate=22P02" in logged
