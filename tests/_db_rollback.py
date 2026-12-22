"""Rollback-isolated PostgreSQL test helper for NFR-05 tests.

Runs real SQL against the configured DATABASE_URL inside an outer transaction
that is always rolled back on exit, so tests never leave dirty rows behind.
Nested `with get_connection() as conn:` blocks are mapped to SQL SAVEPOINTs,
which lets tests assert CheckViolation / UniqueViolation without aborting the
outer transaction.
"""
from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

import crud.follow
import crud.organizer_profile
import crud.users
import db


class _SavepointConnection:
    """Proxy around a live psycopg.Connection that never commits or closes."""

    def __init__(self, conn):
        self._conn = conn
        self._sp_counter = 0
        self._stack: list[str] = []

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def __enter__(self):
        self._sp_counter += 1
        sp_name = f"test_sp_{self._sp_counter}"
        self._stack.append(sp_name)
        with self._conn.cursor() as cur:
            cur.execute(f"SAVEPOINT {sp_name}")
        return self

    def __exit__(self, exc_type, exc, tb):
        sp_name = self._stack.pop()
        with self._conn.cursor() as cur:
            if exc_type is not None:
                cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            cur.execute(f"RELEASE SAVEPOINT {sp_name}")
        return False


@contextmanager
def rollback_db_session():
    """Patch get_connection() across organizer/user/follow modules to share one
    outer transaction that unconditionally rolls back on teardown."""
    raw_conn = db.get_connection()
    raw_conn.autocommit = False
    proxy = _SavepointConnection(raw_conn)

    def _get_conn():
        return proxy

    try:
        with (
            patch.object(db, "get_connection", side_effect=_get_conn),
            patch.object(crud.organizer_profile, "get_connection", side_effect=_get_conn),
            patch.object(crud.follow, "get_connection", side_effect=_get_conn),
            patch.object(crud.users, "get_connection", side_effect=_get_conn),
        ):
            yield raw_conn
    finally:
        raw_conn.rollback()
        raw_conn.close()
