"""Shared fixtures for tests that run against a real PostgreSQL database.

The tests need DATABASE_URL pointing at a local, seeded database
(python -c "import db; db.init_db()" and python -m seed). Without DATABASE_URL
every test is skipped. With a DATABASE_URL whose host is not this machine
(for example the shared Neon database) the run stops before any test, because
the tests insert, update and delete rows.
"""
import os
import sys
import uuid
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import get_connection  # noqa: E402

DATABASE_URL = os.environ.get("DATABASE_URL")
LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}

if DATABASE_URL:
    _host = str(conninfo_to_dict(DATABASE_URL).get("host") or "")
    if _host not in LOCAL_HOSTS and not _host.startswith("/"):
        pytest.exit(f"Refusing to run database tests on host '{_host}': use a local PostgreSQL "
                    "database (the tests insert and delete rows).", returncode=2)


def pytest_collection_modifyitems(config, items):
    if not DATABASE_URL:
        skip = pytest.mark.skip(reason="DATABASE_URL is not set; database tests skipped")
        for item in items:
            item.add_marker(skip)


def run_sql(sql: str, params: dict | None = None) -> list[tuple]:
    """Run one statement in its own committed transaction and return the rows (if any)."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchall() if cur.description else []


def delete_events(event_ids: list[int]) -> None:
    """Test clean-up: delete events with all their orders. Paid orders cannot be deleted
    (sql/rules.sql), so the triggers are off inside this one transaction."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '10s'")
        for table in ("ticket_order", "ticket"):
            cur.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        cur.execute("""DELETE FROM ticket_order WHERE order_id IN (
                         SELECT t.order_id FROM ticket t
                         JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                         WHERE tc.event_id = ANY(%(ids)s))""", {"ids": event_ids})
        cur.execute("DELETE FROM event WHERE event_id = ANY(%(ids)s)", {"ids": event_ids})
        for table in ("ticket_order", "ticket"):
            cur.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")


@pytest.fixture(autouse=True)
def _csrf_off():
    """Most tests post forms directly, without loading the page first. CSRF protection
    is switched off for them and tested on its own in tests/test_csrf_and_a11y.py."""
    if not DATABASE_URL:
        yield
        return
    from app import app

    app.config["CSRF_ENABLED"] = False
    yield
    app.config["CSRF_ENABLED"] = True


@pytest.fixture
def make_user():
    """Factory: make_user(role='user', active=True, full_name=None) -> dict.
    Every user it creates is deleted after the test."""
    created: list[int] = []

    def _make(role: str = "user", active: bool = True, full_name: str | None = None) -> dict:
        tag = uuid.uuid4().hex[:10]
        name = full_name or f"Test User {tag}"
        user_id = run_sql(
            """INSERT INTO users (email, password_hash, full_name, role, is_active)
               VALUES (%(email)s, 'x', %(name)s, %(role)s, %(active)s) RETURNING user_id""",
            {"email": f"test-{tag}@pytest.test", "name": name, "role": role, "active": active},
        )[0][0]
        created.append(user_id)
        return {"user_id": user_id, "email": f"test-{tag}@pytest.test", "full_name": name, "role": role}

    yield _make
    if created:
        run_sql("DELETE FROM users WHERE user_id = ANY(%(ids)s)", {"ids": created})


@pytest.fixture
def make_profile():
    """Factory: make_profile(user_id, status='verified') adds an organizer_profile row
    (deleted with the user by ON DELETE CASCADE)."""

    def _make(user_id: int, status: str = "verified") -> None:
        run_sql(
            """INSERT INTO organizer_profile (organizer_id, display_name, status, verified_at, rejected_at)
               VALUES (%(id)s, 'Pytest Organizer', %(status)s::varchar,
                       CASE WHEN %(status)s::varchar IN ('verified', 'suspended') THEN now() END,
                       CASE WHEN %(status)s::varchar = 'rejected' THEN now() END)""",
            {"id": user_id, "status": status},
        )

    return _make


@pytest.fixture
def only_admins(make_user):
    """Deactivate every active admin of the seed for the test, then restore them.
    only_admins(n) returns n fresh active admins who are then the only active admins."""
    restore = [r[0] for r in run_sql("SELECT user_id FROM users WHERE role = 'admin' AND is_active")]
    run_sql("UPDATE users SET is_active = FALSE WHERE user_id = ANY(%(ids)s)", {"ids": restore})

    def _make(n: int) -> list[dict]:
        return [make_user(role="admin") for _ in range(n)]

    yield _make
    run_sql("UPDATE users SET is_active = TRUE, role = 'admin' WHERE user_id = ANY(%(ids)s)", {"ids": restore})
