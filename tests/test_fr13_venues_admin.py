"""FR-13 (admin edits or deletes venues). The code is Nagehan Raziye Dinç's
venue pages (routes/venues.py, crud/venue.py); these tests check the admin part."""
import uuid

import pytest
from conftest import run_sql

from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


def login(client, user_id: int) -> None:
    with client.session_transaction() as s:
        s["user_id"] = user_id


@pytest.fixture
def make_venue():
    created: list[int] = []

    def _make(created_by: int) -> int:
        venue_id = run_sql(
            """INSERT INTO venue (created_by, name, address, district, city, capacity)
               VALUES (%(by)s, %(name)s, 'Test Sok. No: 1', 'Kadıköy', 'İstanbul', 100)
               RETURNING venue_id""",
            {"by": created_by, "name": f"Pytest Venue {uuid.uuid4().hex[:8]}"},
        )[0][0]
        created.append(venue_id)
        return venue_id

    yield _make
    run_sql("DELETE FROM venue WHERE venue_id = ANY(%(ids)s)", {"ids": created})


def form(**overrides) -> dict:
    data = {"name": f"Edited {uuid.uuid4().hex[:8]}", "address": "Yeni Cad. No: 2",
            "district": "Beşiktaş", "city": "İstanbul", "capacity": "250"}
    return data | overrides


def test_admin_edits_any_venue(client, make_user, make_venue):
    owner = make_user(role="organizer")
    admin = make_user(role="admin")
    venue_id = make_venue(owner["user_id"])
    login(client, admin["user_id"])
    data = form()
    resp = client.post(f"/venues/{venue_id}/edit", data=data)
    assert resp.status_code == 302
    name, capacity = run_sql("SELECT name, capacity FROM venue WHERE venue_id = %(id)s", {"id": venue_id})[0]
    assert (name, capacity) == (data["name"], 250)


def test_admin_deletes_unused_venue(client, make_user, make_venue):
    owner = make_user(role="organizer")
    admin = make_user(role="admin")
    venue_id = make_venue(owner["user_id"])
    login(client, admin["user_id"])
    assert client.post(f"/venues/{venue_id}/delete").status_code == 302
    assert run_sql("SELECT 1 FROM venue WHERE venue_id = %(id)s", {"id": venue_id}) == []


def test_venue_in_use_not_deleted(client, make_user):
    admin = make_user(role="admin")
    venue_id = run_sql("SELECT venue_id FROM event LIMIT 1")[0][0]
    login(client, admin["user_id"])
    client.post(f"/venues/{venue_id}/delete")
    assert run_sql("SELECT 1 FROM venue WHERE venue_id = %(id)s", {"id": venue_id}) == [(1,)]
    with client.session_transaction() as s:
        assert any(cat == "error" for cat, _ in s.get("_flashes", []))


def test_organizer_cannot_edit_others_venue(client, make_user, make_venue):
    owner = make_user(role="organizer")
    other = make_user(role="organizer")
    venue_id = make_venue(owner["user_id"])
    login(client, other["user_id"])
    assert client.post(f"/venues/{venue_id}/edit", data=form()).status_code == 403
    client.post(f"/venues/{venue_id}/delete")
    assert run_sql("SELECT 1 FROM venue WHERE venue_id = %(id)s", {"id": venue_id}) == [(1,)]
