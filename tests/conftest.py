"""Shared fixtures for tests that run against a real PostgreSQL database.

The tests need DATABASE_URL pointing at a local, seeded database
(python -c "import db; db.init_db()" and python -m seed). They are skipped
when DATABASE_URL is not set. Never point DATABASE_URL at the shared Neon
database while running them: they insert and delete rows.
"""
import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL is not set; database tests skipped", allow_module_level=True)

from db import get_connection  # noqa: E402


def run_sql(sql: str, params: dict | None = None) -> list[tuple]:
    """Run one statement in its own committed transaction and return the rows (if any)."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchall() if cur.description else []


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
            """INSERT INTO organizer_profile (organizer_id, display_name, status)
               VALUES (%(id)s, 'Pytest Organizer', %(status)s)""",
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
