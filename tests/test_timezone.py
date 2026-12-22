"""Times are shown in Istanbul time, whatever time zone the database uses (Neon uses GMT)."""
from datetime import datetime, timedelta

import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import add_category, login, make_event  # noqa: F401

from app import app
from db import ISTANBUL, get_connection


@pytest.fixture
def utc_database(monkeypatch):
    """New connections get a UTC session, like the shared Neon database."""
    monkeypatch.setenv("PGTZ", "UTC")
    assert run_sql("SELECT current_setting('TimeZone')")[0][0] == "UTC"


def test_timestamps_come_back_in_istanbul_time(utc_database):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT '2026-12-22 17:00+00'::timestamptz, NULL::timestamptz")
        value, empty = cur.fetchone()
    assert value.strftime("%Y-%m-%d %H:%M") == "2026-12-22 20:00"
    assert value.utcoffset() == timedelta(hours=3)
    assert empty is None


def test_pages_show_the_time_the_organizer_typed(utc_database, make_user, make_profile, make_event):  # noqa: F811
    organizer = make_user(role="organizer")["user_id"]
    make_profile(organizer)
    event_id, _ = make_event(organizer)
    add_category(event_id)
    start = (datetime.now(ISTANBUL) + timedelta(days=20)).replace(hour=20, minute=0, second=0, microsecond=0)
    run_sql("UPDATE event SET start_datetime = %(s)s, end_datetime = %(e)s WHERE event_id = %(id)s",
            {"s": start, "e": start + timedelta(hours=2), "id": event_id})
    run_sql("UPDATE ticket_category SET sales_end = %(end)s WHERE event_id = %(id)s",
            {"end": start - timedelta(hours=2), "id": event_id})
    client = app.test_client()
    login(client, organizer)

    detail = client.get(f"/events/{event_id}").get_data(as_text=True)
    assert start.strftime("%d.%m.%Y · 20:00") in detail and start.strftime("%d.%m.%Y 18:00") in detail
    tickets = client.get(f"/events/{event_id}/tickets").get_data(as_text=True)
    assert start.strftime("%d.%m.%Y 20:00") in tickets and start.strftime("%d.%m.%Y 18:00") in tickets
    for page in ("/organizer/events", "/organizer/sales"):
        assert start.strftime("%d.%m.%Y 20:00") in client.get(page).get_data(as_text=True)
